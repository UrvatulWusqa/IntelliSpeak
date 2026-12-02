"""Server-side calls to Supabase.

Two kinds of calls live here:

* Auth (GoTrue) password sign-in, made with the public key exactly as the
  browser would, so Supabase still applies its own CAPTCHA and rate limits.
* Database calls made with the service-role key, which bypasses RLS. They are
  used only for backend-owned tables such as ``login_attempts`` and for
  creating notifications.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import httpx

from app.core.config import Settings


class SupabaseUnavailable(Exception):
    """Supabase could not be reached or answered with a server error."""


@dataclass(frozen=True)
class PasswordGrantResult:
    ok: bool
    status: int
    # One of: None (success), invalid_credentials, email_not_confirmed,
    # captcha_failed, rate_limited, unknown
    error: str | None = None
    session: dict[str, Any] | None = None


@dataclass(frozen=True)
class FailureResult:
    failed_count: int
    locked_until: datetime | None
    just_locked: bool


class AuthGateway(Protocol):
    async def password_grant(self, email: str, password: str, captcha_token: str | None) -> PasswordGrantResult: ...
    async def lock_status(self, email: str) -> datetime | None: ...
    async def record_failure(self, email: str, ip: str | None) -> FailureResult: ...
    async def reset_failures(self, email: str) -> None: ...
    async def find_user_id(self, email: str) -> str | None: ...
    async def notify(self, user_id: str, *, kind: str, title: str, body: str, link: str | None = None) -> None: ...


def classify_auth_error(status: int, body: Any) -> str:
    """Maps a GoTrue error response to a small set of codes the API exposes."""
    body = body if isinstance(body, dict) else {}
    code = str(body.get("error_code") or body.get("error") or "").lower()
    message = str(body.get("msg") or body.get("error_description") or body.get("message") or "").lower()

    if status == 429 or "rate_limit" in code or "rate limit" in message:
        return "rate_limited"
    if "captcha" in code or "captcha" in message:
        return "captcha_failed"
    if code == "email_not_confirmed" or "not confirmed" in message:
        return "email_not_confirmed"
    if code in {"invalid_credentials", "invalid_grant"} or "invalid login credentials" in message:
        return "invalid_credentials"
    return "unknown"


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def service_headers(service_key: str) -> dict[str, str]:
    """Headers for service-role database calls.

    New ``sb_secret_...`` keys go in the ``apikey`` header only. Legacy
    service_role keys are JWTs and are also sent as a bearer token.
    """
    headers = {"apikey": service_key, "Content-Type": "application/json"}
    if not service_key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {service_key}"
    return headers


class SupabaseGateway:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self.settings = settings
        self.base = settings.supabase_base_url
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(10.0))

    async def aclose(self) -> None:
        await self.client.aclose()

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self.client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise SupabaseUnavailable(str(exc)) from exc
        if response.status_code >= 500:
            raise SupabaseUnavailable(f"Supabase returned {response.status_code}")
        return response

    async def _rpc(self, fn: str, payload: dict[str, Any]) -> Any:
        response = await self._request(
            "POST",
            f"{self.base}/rest/v1/rpc/{fn}",
            json=payload,
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"rpc {fn} failed with {response.status_code}: {response.text[:200]}")
        return response.json() if response.content else None

    async def password_grant(self, email: str, password: str, captcha_token: str | None) -> PasswordGrantResult:
        payload: dict[str, Any] = {"email": email, "password": password}
        if captcha_token:
            payload["gotrue_meta_security"] = {"captcha_token": captcha_token}
        response = await self._request(
            "POST",
            f"{self.base}/auth/v1/token",
            params={"grant_type": "password"},
            json=payload,
            headers={"apikey": self.settings.supabase_anon_key, "Content-Type": "application/json"},
        )
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code == 200:
            return PasswordGrantResult(ok=True, status=200, session=body)
        return PasswordGrantResult(ok=False, status=response.status_code, error=classify_auth_error(response.status_code, body))

    async def lock_status(self, email: str) -> datetime | None:
        return _parse_ts(await self._rpc("login_lock_status", {"p_email": email}))

    async def record_failure(self, email: str, ip: str | None) -> FailureResult:
        rows = await self._rpc(
            "record_login_failure",
            {
                "p_email": email,
                "p_ip": ip,
                "p_max": self.settings.login_max_attempts,
                "p_lock_minutes": self.settings.login_lock_minutes,
            },
        )
        row = rows[0] if isinstance(rows, list) and rows else (rows or {})
        return FailureResult(
            failed_count=int(row.get("failed_count") or 0),
            locked_until=_parse_ts(row.get("locked_until")),
            just_locked=bool(row.get("just_locked")),
        )

    async def reset_failures(self, email: str) -> None:
        await self._rpc("reset_login_attempts", {"p_email": email})

    async def find_user_id(self, email: str) -> str | None:
        response = await self._request(
            "GET",
            f"{self.base}/rest/v1/profiles",
            params={"select": "id", "email": f"eq.{email}", "limit": "1"},
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code >= 400:
            return None
        rows = response.json()
        return rows[0]["id"] if rows else None

    async def notify(self, user_id: str, *, kind: str, title: str, body: str, link: str | None = None) -> None:
        response = await self._request(
            "POST",
            f"{self.base}/rest/v1/notifications",
            json={"user_id": user_id, "kind": kind, "title": title, "body": body, "link": link},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=minimal"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"notification insert failed with {response.status_code}")
