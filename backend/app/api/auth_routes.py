"""Email and password sign-in with account lockout (FR1.1, FR1.7, E13, E14).

The browser posts credentials here instead of calling Supabase directly, so the
backend can count consecutive failures per email and lock the email for a while
after too many. Unknown and registered emails are treated the same, so the
response never reveals whether an account exists.

On success the Supabase session (access and refresh tokens) is returned and the
frontend hands it to supabase-js with ``setSession``.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from app.core.config import Settings, get_settings
from app.services.supabase_gateway import AuthGateway, SupabaseUnavailable

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")

MESSAGES = {
    "invalid_credentials": "The email or password is incorrect.",
    "email_not_confirmed": "Please confirm your email address before signing in. Check your inbox for the link.",
    "captcha_failed": "The security check failed. Please complete it again.",
    "rate_limited": "Too many sign-in requests right now. Please wait a few minutes and try again.",
    "auth_unavailable": "Sign-in is temporarily unavailable. Please try again shortly.",
}


class LoginRequest(BaseModel):
    email: Annotated[str, Field(min_length=3, max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=128)]
    captcha_token: str | None = Field(default=None, max_length=4096)

    @field_validator("email")
    @classmethod
    def normalise_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not EMAIL_RE.match(value):
            raise ValueError("Enter a valid email address.")
        return value


def _error(status: int, code: str, message: str | None = None, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"detail": message or MESSAGES[code], "code": code}, status_code=status, headers=headers)


def _locked(locked_until: datetime) -> JSONResponse:
    seconds = math.ceil((locked_until - datetime.now(timezone.utc)).total_seconds())
    # Clamp: if this machine's clock is behind the database's, never claim more than the lock length.
    seconds = min(max(1, seconds), get_settings().login_lock_minutes * 60)
    minutes = math.ceil(seconds / 60)
    return _error(
        429,
        "account_locked",
        f"Too many failed sign-in attempts. Sign-in for this account is paused for "
        f"{minutes} more minute{'s' if minutes != 1 else ''}. You can reset your password instead.",
        headers={"Retry-After": str(seconds)},
    )


def client_ip(request: Request, settings: Settings) -> str | None:
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


_gateway: AuthGateway | None = None


def get_gateway() -> AuthGateway:
    global _gateway
    if _gateway is None:
        from app.services.supabase_gateway import SupabaseGateway

        _gateway = SupabaseGateway(get_settings())
    return _gateway


@router.post("/login")
async def login(
    payload: LoginRequest,
    request: Request,
    gateway: AuthGateway = Depends(get_gateway),
    settings: Settings = Depends(get_settings),
):
    email = payload.email
    try:
        locked_until = await gateway.lock_status(email)
        if locked_until:
            return _locked(locked_until)

        result = await gateway.password_grant(email, payload.password, payload.captcha_token)

        if result.ok:
            await gateway.reset_failures(email)
            session = result.session or {}
            return {
                "access_token": session.get("access_token"),
                "refresh_token": session.get("refresh_token"),
                "expires_in": session.get("expires_in"),
                "expires_at": session.get("expires_at"),
                "token_type": session.get("token_type", "bearer"),
            }

        if result.error == "invalid_credentials":
            failure = await gateway.record_failure(email, client_ip(request, settings))
            if failure.just_locked and failure.locked_until:
                await _notify_lock(gateway, email, settings)
                return _locked(failure.locked_until)
            return _error(401, "invalid_credentials")

        if result.error == "email_not_confirmed":
            return _error(403, "email_not_confirmed")
        if result.error == "captcha_failed":
            return _error(400, "captcha_failed")
        if result.error == "rate_limited":
            return _error(429, "rate_limited")

        logger.warning("Unexpected Supabase sign-in response: status %s", result.status)
        return _error(503, "auth_unavailable")
    except SupabaseUnavailable as exc:
        # Never log credentials; the exception text holds only status details.
        logger.error("Supabase unavailable during sign-in: %s", exc)
        return _error(503, "auth_unavailable")


async def _notify_lock(gateway: AuthGateway, email: str, settings: Settings) -> None:
    """E14: tell the account owner, if the email belongs to a real account."""
    try:
        user_id = await gateway.find_user_id(email)
        if user_id:
            await gateway.notify(
                user_id,
                kind="security",
                title="Sign-in paused after failed attempts",
                body=(
                    f"There were {settings.login_max_attempts} failed sign-in attempts on your account, so "
                    f"password sign-in was paused for {settings.login_lock_minutes} minutes. If this wasn't "
                    "you, consider changing your password."
                ),
                link="/profile",
            )
    except SupabaseUnavailable as exc:
        logger.error("Could not create lockout notification: %s", exc)
