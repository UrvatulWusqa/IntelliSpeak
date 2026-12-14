"""Server-side calls to Supabase.

Two kinds of calls live here:

* Auth (GoTrue) password sign-in, made with the public key exactly as the
  browser would, so Supabase still applies its own CAPTCHA and rate limits.
* Database calls made with the service-role key, which bypasses RLS. They are
  used only for backend-owned tables such as ``login_attempts`` and for
  creating notifications.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)


class SupabaseUnavailable(Exception):
    """Supabase could not be reached or answered with a server error."""


class QuotaExceeded(Exception):
    """``reserve_ai_quota`` refused: ``scope`` is "user" (daily limit) or "project" (shared guard)."""

    def __init__(self, scope: str):
        super().__init__(f"{scope}_quota")
        self.scope = scope


class StateConflict(Exception):
    """A database function refused because of the row's status (``invalid_state``)."""


class JobRefused(Exception):
    """A database function refused with a code: not_found, job_in_progress or invalid_state."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class FileMissing(Exception):
    """A Storage object that should exist doesn't."""


class SlidesChanged(StateConflict):
    """``save_script``: the slides were added or removed while the job ran."""


def _error_message(response: httpx.Response) -> str:
    """The ``message`` of a PostgREST error body, e.g. what ``raise exception`` said."""
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("message", "")) if isinstance(body, dict) else ""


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

    # -- Module 2: AI usage and quotas (spec 6.10) ---------------------------

    async def reserve_ai_quota(
        self,
        *,
        user_id: str,
        kind: str,
        bucket: str,
        user_limit: int,
        project_limit: int,
        window_start: datetime,
    ) -> int:
        """Returns the new ``ai_usage`` id, or raises ``QuotaExceeded``."""
        response = await self._request(
            "POST",
            f"{self.base}/rest/v1/rpc/reserve_ai_quota",
            json={
                "p_user": user_id,
                "p_kind": kind,
                "p_bucket": bucket,
                "p_user_limit": user_limit,
                "p_project_limit": project_limit,
                "p_window_start": window_start.isoformat(),
            },
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code >= 400:
            message = _error_message(response)
            if message in ("user_quota", "project_quota"):
                raise QuotaExceeded(message.removesuffix("_quota"))
            raise SupabaseUnavailable(f"rpc reserve_ai_quota failed with {response.status_code}")
        return int(response.json())

    async def settle_ai_usage(
        self,
        usage_id: int,
        *,
        status: str,
        counted: bool,
        model: str | None,
        input_tokens: int,
        output_tokens: int,
        latency_ms: int,
        gemini_requests: int,
        images_sent: int | None = None,
    ) -> None:
        """Records how a reserved call ended. ``counted=False`` refunds the user's slot.
        ``images_sent`` is only given for import scripts (migration 20261210000000)."""
        body = {
            "status": status,
            "counted": counted,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_ms": latency_ms,
            "gemini_requests": gemini_requests,
        }
        if images_sent is not None:
            body["images_sent"] = images_sent

        async def patch(fields: dict[str, Any]):
            return await self._request(
                "PATCH",
                f"{self.base}/rest/v1/ai_usage",
                params={"id": f"eq.{usage_id}"},
                json=fields,
                headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=minimal"},
            )

        response = await patch(body)
        if response.status_code == 400 and "images_sent" in body:
            # The column comes with a later migration; never let it block settling or a refund.
            logger.warning("ai_usage.images_sent is missing (apply 20261210000000); settling without it")
            body.pop("images_sent")
            response = await patch(body)
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"ai_usage update failed with {response.status_code}")

    async def refund_ai_quota(self, usage_id: int, status: str) -> None:
        await self._rpc("refund_ai_quota", {"p_id": usage_id, "p_status": status})

    async def record_invalid_brief(self, *, user_id: str, user_limit: int, window_start: datetime) -> int:
        """Counts a brief the server refused (FR2.8.5). Returns the ``ai_usage`` id, or raises
        ``QuotaExceeded("user")`` when the day's allowance is already used."""
        response = await self._request(
            "POST",
            f"{self.base}/rest/v1/rpc/record_invalid_brief",
            json={"p_user": user_id, "p_limit": user_limit, "p_window_start": window_start.isoformat()},
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code >= 400:
            if _error_message(response) == "user_quota":
                raise QuotaExceeded("user")
            raise SupabaseUnavailable(f"rpc record_invalid_brief failed with {response.status_code}")
        return int(response.json())

    async def ai_usage_counts(self, user_id: str, window_start: datetime) -> dict[str, int]:
        rows = await self._rpc("get_ai_usage", {"p_user": user_id, "p_window_start": window_start.isoformat()})
        return {row["bucket"]: int(row["used"]) for row in rows or []}

    # -- Module 2: presentations and outlines (spec 6.2) ------------------------
    # The service key bypasses RLS, so every read is filtered by the owner too.

    async def _select(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        response = await self._request(
            "GET",
            f"{self.base}/rest/v1/{table}",
            params=params,
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"{table} read failed with {response.status_code}")
        return response.json()

    async def get_prompt_profile(self, user_id: str) -> dict[str, Any] | None:
        """Only what may be sent to Gemini: skill level and feedback categories (FR2.2.3)."""
        rows = await self._select("profiles", {"select": "skill_level,presentation_goals", "id": f"eq.{user_id}"})
        return rows[0] if rows else None

    async def get_presentation(self, presentation_id: str, user_id: str) -> dict[str, Any] | None:
        rows = await self._select(
            "presentations", {"select": "*", "id": f"eq.{presentation_id}", "user_id": f"eq.{user_id}"}
        )
        return rows[0] if rows else None

    async def outline_slides(self, presentation_id: str) -> list[dict[str, Any]]:
        return await self._select(
            "presentation_slides",
            {"select": "id,position,title,bullets", "presentation_id": f"eq.{presentation_id}", "order": "position"},
        )

    async def create_ai_presentation(self, user_id: str, brief: dict[str, Any], slides: list[dict[str, str]]) -> str:
        """Saves a new presentation and its outline in one transaction; returns its id."""
        return str(await self._rpc("create_ai_presentation", {"p_user": user_id, "p_brief": brief, "p_slides": slides}))

    async def replace_outline(self, presentation_id: str, user_id: str, slides: list[dict[str, str]]) -> None:
        """Swaps every slide in one transaction. ``StateConflict`` unless the deck is in outline or failed."""
        response = await self._request(
            "POST",
            f"{self.base}/rest/v1/rpc/replace_outline",
            json={"p_presentation": presentation_id, "p_user": user_id, "p_slides": slides},
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code >= 400:
            if _error_message(response) == "invalid_state":
                raise StateConflict(presentation_id)
            raise SupabaseUnavailable(f"rpc replace_outline failed with {response.status_code}")

    # -- Module 2: the script job (spec 6.3) ----------------------------------

    async def _rpc_raw(self, fn: str, payload: dict[str, Any]) -> httpx.Response:
        return await self._request(
            "POST",
            f"{self.base}/rest/v1/rpc/{fn}",
            json=payload,
            headers=service_headers(self.settings.supabase_service_role_key),
        )

    async def start_script_job(
        self,
        presentation_id: str,
        user_id: str,
        *,
        kind: str,
        user_limit: int,
        project_limit: int,
        window_start: datetime,
    ) -> int:
        """Locks the deck (status generating) and reserves 1 generation; returns the ai_usage id."""
        response = await self._rpc_raw("start_script_job", {
            "p_presentation": presentation_id, "p_user": user_id, "p_kind": kind,
            "p_user_limit": user_limit, "p_project_limit": project_limit,
            "p_window_start": window_start.isoformat(),
        })
        if response.status_code >= 400:
            message = _error_message(response)
            if message in ("user_quota", "project_quota"):
                raise QuotaExceeded(message.removesuffix("_quota"))
            if message in ("not_found", "job_in_progress", "invalid_state"):
                raise JobRefused(message)
            raise SupabaseUnavailable(f"rpc start_script_job failed with {response.status_code}")
        return int(response.json())

    async def update_job(self, presentation_id: str, progress: int, label: str) -> None:
        """Progress for the browser (Realtime). Only while the job still owns the deck."""
        response = await self._request(
            "PATCH",
            f"{self.base}/rest/v1/presentations",
            params={"id": f"eq.{presentation_id}", "status": "eq.generating"},
            json={"job_progress": progress, "job_label": label},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=minimal"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"job progress update failed with {response.status_code}")

    async def save_script(self, presentation_id: str, user_id: str, slides: list[dict[str, Any]]) -> None:
        """Snapshots and updates every slide, then marks the deck ready, in one transaction."""
        response = await self._rpc_raw(
            "save_script", {"p_presentation": presentation_id, "p_user": user_id, "p_slides": slides}
        )
        if response.status_code >= 400:
            message = _error_message(response)
            if message == "slides_changed":
                raise SlidesChanged(presentation_id)
            if message == "invalid_state":
                raise StateConflict(presentation_id)
            raise SupabaseUnavailable(f"rpc save_script failed with {response.status_code}: {response.text[:200]}")

    async def fail_script_job(self, presentation_id: str, user_id: str, *, code: str, label: str) -> bool:
        """generating -> failed. False when the job no longer owned the deck."""
        return bool(await self._rpc(
            "fail_script_job",
            {"p_presentation": presentation_id, "p_user": user_id, "p_error": code, "p_label": label},
        ))

    async def sweep_stuck_jobs(self, minutes: int, label: str) -> list[dict[str, Any]]:
        """Fails and refunds jobs generating for longer than ``minutes``; returns {id, user_id, title}."""
        return await self._rpc("sweep_stuck_jobs", {"p_minutes": minutes, "p_label": label}) or []

    # -- Module 2: the editor and export (spec 6.8, FR2.3.6) --------------------

    async def export_slides(self, presentation_id: str) -> list[dict[str, Any]]:
        return await self._select("presentation_slides", {
            "select": "id,position,title,bullets,script,talking_points,layout,layout_data,image_path",
            "presentation_id": f"eq.{presentation_id}", "order": "position",
        })

    async def get_slide(self, slide_id: str, user_id: str) -> dict[str, Any] | None:
        rows = await self._select("presentation_slides", {
            "select": "id,presentation_id,position,title,bullets,script,talking_points,points_stale,layout,"
                      "layout_data,word_count",
            "id": f"eq.{slide_id}", "user_id": f"eq.{user_id}",
        })
        return rows[0] if rows else None

    async def restore_slide_revision(self, slide_id: str, revision_id: str, user_id: str) -> str:
        """Restores a revision, saving the current state first; returns that new revision's id."""
        response = await self._rpc_raw(
            "restore_slide_revision", {"p_slide": slide_id, "p_revision": revision_id, "p_user": user_id}
        )
        if response.status_code >= 400:
            message = _error_message(response)
            if message in ("not_found", "invalid_state"):
                raise JobRefused(message)
            raise SupabaseUnavailable(f"rpc restore_slide_revision failed with {response.status_code}")
        return str(response.json())

    # -- Module 2: AI chat refinement (spec 6.4, 6.6) ----------------------------

    async def slide_titles(self, presentation_id: str) -> list[dict[str, Any]]:
        return await self._select("presentation_slides", {
            "select": "id,position,title", "presentation_id": f"eq.{presentation_id}", "order": "position",
        })

    async def refine_history(self, slide_id: str, user_id: str, limit: int) -> list[dict[str, Any]]:
        """The slide's last ``limit`` chat messages, oldest first."""
        rows = await self._select("refine_messages", {
            "select": "role,content,proposal,proposal_state,created_at",
            "slide_id": f"eq.{slide_id}", "user_id": f"eq.{user_id}",
            "order": "created_at.desc", "limit": str(limit),
        })
        return list(reversed(rows))

    async def get_refine_message(self, message_id: str, user_id: str) -> dict[str, Any] | None:
        rows = await self._select("refine_messages", {
            "select": "id,slide_id,role,proposal,proposal_state", "id": f"eq.{message_id}", "user_id": f"eq.{user_id}",
        })
        return rows[0] if rows else None

    async def save_refine_exchange(self, slide_id: str, user_id: str, user_msg: dict[str, Any],
                                   assistant_msg: dict[str, Any], sent_at: datetime) -> list[dict[str, Any]]:
        """Saves the user's message and the reply together; returns both rows, user first."""
        response = await self._rpc_raw("save_refine_exchange", {
            "p_slide": slide_id, "p_user": user_id, "p_user_msg": user_msg, "p_assistant_msg": assistant_msg,
            "p_sent_at": sent_at.isoformat(),
        })
        if response.status_code >= 400:
            if _error_message(response) == "not_found":
                raise JobRefused("not_found")
            raise SupabaseUnavailable(f"rpc save_refine_exchange failed with {response.status_code}")
        return response.json()

    async def apply_refine_proposal(self, message_id: str, user_id: str) -> dict[str, Any]:
        """{result: applied | stale | not_found | invalid_state, slide_id?, revision_id?}"""
        response = await self._rpc_raw("apply_refine_proposal", {"p_message": message_id, "p_user": user_id})
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"rpc apply_refine_proposal failed with {response.status_code}")
        return response.json()

    async def discard_proposal(self, message_id: str, user_id: str) -> bool:
        """Marks a pending proposal discarded; False if it wasn't pending."""
        response = await self._request(
            "PATCH",
            f"{self.base}/rest/v1/refine_messages",
            params={"id": f"eq.{message_id}", "user_id": f"eq.{user_id}", "proposal_state": "eq.pending"},
            json={"proposal_state": "discarded"},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=representation"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"refine_messages update failed with {response.status_code}")
        return bool(response.json())

    async def save_points(self, slide_id: str, user_id: str, points: list[str], script: str) -> str:
        """Stores refreshed points (a revision is saved first); returns the revision id."""
        response = await self._rpc_raw(
            "save_points", {"p_slide": slide_id, "p_user": user_id, "p_points": points, "p_script": script}
        )
        if response.status_code >= 400:
            message = _error_message(response)
            if message in ("not_found", "invalid_state"):
                raise JobRefused(message)
            raise SupabaseUnavailable(f"rpc save_points failed with {response.status_code}")
        return str(response.json())

    async def delete_presentation(self, presentation_id: str, user_id: str) -> None:
        """Deletes the row; slides, revisions and chat go with it (cascade)."""
        response = await self._request(
            "DELETE",
            f"{self.base}/rest/v1/presentations",
            params={"id": f"eq.{presentation_id}", "user_id": f"eq.{user_id}"},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=minimal"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"presentation delete failed with {response.status_code}")

    async def download_file(self, bucket: str, path: str) -> bytes:
        response = await self._request(
            "GET",
            f"{self.base}/storage/v1/object/{bucket}/{path}",
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code in (400, 404):
            raise FileMissing(f"{bucket}/{path}")
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"storage download failed with {response.status_code}")
        return response.content

    async def remove_files(self, bucket: str, paths: list[str]) -> None:
        """Deletes Storage objects; missing ones are ignored by Storage."""
        if not paths:
            return
        response = await self._request(
            "DELETE",
            f"{self.base}/storage/v1/object/{bucket}",
            json={"prefixes": paths},
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"storage delete failed with {response.status_code}")

    # -- Module 2: PPTX import and slide images (spec 6.7) ----------------------

    async def upload_file(self, bucket: str, path: str, data: bytes, content_type: str) -> None:
        """Writes a Storage object, replacing one already at that path."""
        headers = {**service_headers(self.settings.supabase_service_role_key),
                   "Content-Type": content_type, "x-upsert": "true"}
        response = await self._request("POST", f"{self.base}/storage/v1/object/{bucket}/{path}",
                                       content=data, headers=headers)
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"storage upload failed with {response.status_code}")

    async def copy_file(self, bucket: str, source: str, destination: str) -> None:
        response = await self._request(
            "POST",
            f"{self.base}/storage/v1/object/copy",
            json={"bucketId": bucket, "sourceKey": source, "destinationKey": destination},
            headers=service_headers(self.settings.supabase_service_role_key),
        )
        if response.status_code in (400, 404):
            raise FileMissing(f"{bucket}/{source}")
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"storage copy failed with {response.status_code}")

    async def insert_import(self, row: dict[str, Any]) -> dict[str, Any]:
        response = await self._request(
            "POST",
            f"{self.base}/rest/v1/presentation_imports",
            json=row,
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=representation"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"import insert failed with {response.status_code}: {response.text[:200]}")
        return response.json()[0]

    async def get_import(self, import_id: str, user_id: str) -> dict[str, Any] | None:
        rows = await self._select("presentation_imports", {
            "select": "id,user_id,storage_path,original_name,status,extracted,slide_count,notes_count,presentation_id",
            "id": f"eq.{import_id}", "user_id": f"eq.{user_id}",
        })
        return rows[0] if rows else None

    async def abandon_imports(self, import_ids: list[str]) -> None:
        """Marks uploads as abandoned (Replace, or the 24-hour clean-up)."""
        if not import_ids:
            return
        response = await self._request(
            "PATCH",
            f"{self.base}/rest/v1/presentation_imports",
            params={"id": f"in.({','.join(import_ids)})", "status": "in.(analyzed,rejected)"},
            json={"status": "abandoned"},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=minimal"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"import update failed with {response.status_code}")

    async def stale_imports(self, before: datetime, limit: int = 200) -> list[dict[str, Any]]:
        """Uploads still analyzed or rejected that were made before ``before``."""
        return await self._select("presentation_imports", {
            "select": "id,storage_path", "status": "in.(analyzed,rejected)",
            "created_at": f"lt.{before.isoformat()}", "order": "created_at", "limit": str(limit),
        })

    async def commit_import(self, import_id: str, user_id: str, *, presentation_id: str, title: str, mode: str,
                            duration_min: int | None, original_path: str, render_status: str,
                            slides: list[dict[str, Any]], user_limit: int, project_limit: int,
                            window_start: datetime) -> int | None:
        """Creates the presentation and its slides; returns the reserved ai_usage id for mode ai."""
        response = await self._rpc_raw("commit_import", {
            "p_import": import_id, "p_user": user_id, "p_presentation": presentation_id, "p_title": title,
            "p_mode": mode, "p_duration": duration_min, "p_original_path": original_path,
            "p_render_status": render_status, "p_slides": slides, "p_user_limit": user_limit,
            "p_project_limit": project_limit, "p_window_start": window_start.isoformat(),
        })
        if response.status_code >= 400:
            message = _error_message(response)
            if message in ("user_quota", "project_quota"):
                raise QuotaExceeded(message.removesuffix("_quota"))
            if message in ("not_found", "invalid_state"):
                raise JobRefused(message)
            raise SupabaseUnavailable(f"rpc commit_import failed with {response.status_code}: {response.text[:200]}")
        body = response.json()
        return int(body) if body is not None else None

    async def import_slides(self, presentation_id: str) -> list[dict[str, Any]]:
        return await self._select("presentation_slides", {
            "select": "id,position,title,bullets,speaker_notes,image_path",
            "presentation_id": f"eq.{presentation_id}", "order": "position",
        })

    async def import_extracted(self, presentation_id: str) -> list[dict[str, Any]] | None:
        """The analyzed text of the import that made this presentation (title, kicker, blocks, notes)."""
        rows = await self._select("presentation_imports", {
            "select": "extracted", "presentation_id": f"eq.{presentation_id}", "status": "eq.committed",
            "order": "created_at.desc", "limit": "1",
        })
        extracted = rows[0].get("extracted") if rows else None
        return extracted if isinstance(extracted, list) else None

    async def set_render_status(self, presentation_id: str, status: str, *, current: tuple[str, ...]) -> bool:
        """Moves render_status to ``status`` only from one of ``current``; False if it wasn't."""
        response = await self._request(
            "PATCH",
            f"{self.base}/rest/v1/presentations",
            params={"id": f"eq.{presentation_id}", "render_status": f"in.({','.join(current)})", "select": "id"},
            json={"render_status": status},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=representation"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"render status update failed with {response.status_code}")
        return bool(response.json())

    async def fail_unfinished_renders(self) -> int:
        """At startup: renders a restart cut short become failed (Retry). Returns how many."""
        response = await self._request(
            "PATCH",
            f"{self.base}/rest/v1/presentations",
            params={"render_status": "in.(pending,rendering)", "select": "id"},
            json={"render_status": "failed"},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=representation"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"render status update failed with {response.status_code}")
        return len(response.json())

    # -- Coaching (spec 6.9) ----------------------------------------------------

    async def coaching_profile(self, user_id: str) -> dict[str, Any] | None:
        """The profile fields focus areas are worked out from."""
        rows = await self._select("profiles", {
            "select": "skill_level,presentation_goals,alert_pace,alert_filler_words,alert_pauses",
            "id": f"eq.{user_id}",
        })
        return rows[0] if rows else None

    async def latest_analysis(self, user_id: str) -> list[dict[str, Any]]:
        """Completed analysis results, newest first (the latest session's come first)."""
        return await self._select("analysis_results", {
            "select": "session_id,module,score,metrics,created_at", "user_id": f"eq.{user_id}",
            "status": "eq.completed", "module": "in.(speech,body_language,facial,content)",
            "order": "created_at.desc", "limit": "20",
        })

    async def focus_areas(self, user_id: str) -> list[dict[str, Any]]:
        return await self._select("user_focus_areas", {
            "select": "area,rank,source,input_hash", "user_id": f"eq.{user_id}", "order": "rank",
        })

    async def user_exercises(self, user_id: str) -> list[dict[str, Any]]:
        return await self._select("user_exercises", {
            "select": "exercise_id,focus_area,assigned_at,completed_at,"
                      "exercise_catalog(title,instructions,category,sort_order)",
            "user_id": f"eq.{user_id}",
        })

    async def catalog_ids(self, areas: list[str], level: str) -> list[dict[str, Any]]:
        """Active catalogue exercises for these areas at this skill level."""
        return await self._select("exercise_catalog", {
            "select": "id,focus_area", "focus_area": f"in.({','.join(areas)})", "active": "eq.true",
            "skill_levels": f"cs.{{{level}}}",
        })

    async def save_focus_areas(self, user_id: str, areas: list[str], source: str, input_hash: str,
                               level: str) -> None:
        await self._rpc("save_focus_areas", {
            "p_user": user_id, "p_areas": areas, "p_source": source, "p_hash": input_hash, "p_level": level,
        })

    async def assign_more_exercises(self, user_id: str, area: str, level: str) -> int:
        response = await self._rpc_raw("assign_more_exercises", {"p_user": user_id, "p_area": area, "p_level": level})
        if response.status_code >= 400:
            message = _error_message(response)
            if message in ("not_found", "invalid_state", "no_more_exercises"):
                raise JobRefused(message)
            raise SupabaseUnavailable(f"rpc assign_more_exercises failed with {response.status_code}")
        return int(response.json() or 0)

    async def save_slide_images(self, presentation_id: str, user_id: str, images: list[dict[str, Any]]) -> bool:
        return bool(await self._rpc(
            "save_slide_images", {"p_presentation": presentation_id, "p_user": user_id, "p_images": images}
        ))

    # -- Module 4: recordings (spec 5.1) ------------------------------------------
    # Sessions are created and changed only here, with the service key; every
    # call is filtered by the owner and by session_type = upload.

    RECORDING_COLUMNS = ("id,user_id,title,status,media_status,audio_key,video_key,duration_seconds,"
                         "audio_bytes,video_bytes,presentation_id,retention_expires_at")

    async def insert_session(self, row: dict[str, Any]) -> None:
        response = await self._request(
            "POST", f"{self.base}/rest/v1/sessions", json=row,
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=minimal"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"session insert failed with {response.status_code}")

    async def get_recording(self, session_id: str, user_id: str) -> dict[str, Any] | None:
        rows = await self._select("sessions", {
            "select": self.RECORDING_COLUMNS, "id": f"eq.{session_id}", "user_id": f"eq.{user_id}",
            "session_type": "eq.upload",
        })
        return rows[0] if rows else None

    async def update_recording(self, session_id: str, user_id: str, fields: dict[str, Any], *,
                               media_status: tuple[str, ...]) -> bool:
        """Updates the session only while its media_status is one of ``media_status``; False otherwise."""
        response = await self._request(
            "PATCH", f"{self.base}/rest/v1/sessions",
            params={"id": f"eq.{session_id}", "user_id": f"eq.{user_id}", "session_type": "eq.upload",
                    "media_status": f"in.({','.join(media_status)})", "select": "id"},
            json=fields,
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=representation"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"session update failed with {response.status_code}")
        return bool(response.json())

    async def queue_run(self, session_id: str, user_id: str, module: str, environment: str) -> str:
        """Creates the session's run for ``module`` (status queued), stamped with the dispatching
        ``environment`` (migration 20261216000000), and returns its id; an existing run is kept."""
        headers = {**service_headers(self.settings.supabase_service_role_key),
                   "Prefer": "resolution=ignore-duplicates,return=representation"}
        response = await self._request(
            "POST", f"{self.base}/rest/v1/analysis_module_runs", params={"on_conflict": "session_id,module"},
            json={"session_id": session_id, "user_id": user_id, "module": module, "environment": environment},
            headers=headers,
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"run insert failed with {response.status_code}")
        rows = response.json() or await self._select("analysis_module_runs", {
            "select": "id", "session_id": f"eq.{session_id}", "module": f"eq.{module}"})
        return str(rows[0]["id"])

    async def retry_runs(self, session_id: str, user_id: str, environment: str) -> list[str]:
        """Re-queues the session's failed runs for ``environment`` (migrations 20261214000000,
        20261216000000); their ids, or none."""
        rows = await self._rpc("retry_session_runs",
                               {"p_session": session_id, "p_user": user_id, "p_environment": environment})
        return [str(r if not isinstance(r, dict) else next(iter(r.values()))) for r in rows or []]

    async def ping(self) -> None:
        """A cheap read with the service key, for the health check; raises when unreachable."""
        response = await self._request("GET", f"{self.base}/rest/v1/sessions",
                                       params={"select": "id", "limit": "1"},
                                       headers=service_headers(self.settings.supabase_service_role_key))
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"ping failed with {response.status_code}")

    async def analysis_usage_count(self, runner: str) -> int:
        """Runs claimed this calendar month (UTC) by one runner (migration 20261215000000)."""
        return int(await self._rpc("analysis_usage_count", {"p_runner": runner}) or 0)

    async def watchdog_runs(self, environment: str, stale_s: int, timeout_s: int) -> list[dict[str, str]]:
        """Fails ``environment``'s runs past the time limit, re-queues or fails its silent ones: [{run_id, action}]."""
        rows = await self._rpc("watchdog_runs",
                               {"p_environment": environment, "p_stale_s": stale_s, "p_timeout_s": timeout_s})
        return [{"run_id": str(r["run_id"]), "action": r["action"]} for r in rows or []]

    async def redispatch_queued_runs(self, environment: str, older_s: int, limit: int = 20) -> list[str]:
        """``environment``'s queued runs nobody claimed for ``older_s`` seconds, handed out once per period."""
        rows = await self._rpc("redispatch_queued_runs",
                               {"p_environment": environment, "p_older_s": older_s, "p_limit": limit})
        return [str(r if not isinstance(r, dict) else next(iter(r.values()))) for r in rows or []]

    async def expired_recordings(self, now: datetime, limit: int) -> list[dict[str, Any]]:
        """Upload sessions past ``retention_expires_at`` whose media isn't deleted (spec 6.14), oldest first."""
        return await self._select("sessions", {
            "select": "id,audio_key,video_key", "session_type": "eq.upload",
            "retention_expires_at": f"lt.{now.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}", "media_status": "neq.deleted",
            "order": "retention_expires_at", "limit": str(limit)})

    async def mark_media_deleted(self, session_id: str) -> bool:
        """media_status = deleted, unless it already is; False when nothing changed."""
        response = await self._request(
            "PATCH", f"{self.base}/rest/v1/sessions",
            params={"id": f"eq.{session_id}", "media_status": "neq.deleted", "select": "id"},
            json={"media_status": "deleted"},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=representation"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"media update failed with {response.status_code}")
        return bool(response.json())

    async def delete_recording(self, session_id: str, user_id: str) -> None:
        """Deletes the session; its runs, transcript and results go with it (cascade)."""
        response = await self._request(
            "DELETE", f"{self.base}/rest/v1/sessions",
            params={"id": f"eq.{session_id}", "user_id": f"eq.{user_id}", "session_type": "eq.upload"},
            headers={**service_headers(self.settings.supabase_service_role_key), "Prefer": "return=minimal"},
        )
        if response.status_code >= 400:
            raise SupabaseUnavailable(f"session delete failed with {response.status_code}")
