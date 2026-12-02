"""Tests for the HTTP shape of SupabaseGateway, using a mock transport."""

import asyncio
import json

import httpx
import pytest

from app.core.config import Settings
from app.services.supabase_gateway import (
    SupabaseGateway,
    SupabaseUnavailable,
    classify_auth_error,
    service_headers,
)

SETTINGS = Settings(
    supabase_url="https://example.supabase.co/",
    supabase_anon_key="sb_publishable_x",
    supabase_service_role_key="sb_secret_y",
)


def make_gateway(handler):
    return SupabaseGateway(SETTINGS, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (400, {"error_code": "invalid_credentials", "msg": "Invalid login credentials"}, "invalid_credentials"),
        (400, {"error": "invalid_grant", "error_description": "Invalid login credentials"}, "invalid_credentials"),
        (400, {"error_code": "email_not_confirmed", "msg": "Email not confirmed"}, "email_not_confirmed"),
        (400, {"error_code": "captcha_failed", "msg": "captcha protection: request disallowed"}, "captcha_failed"),
        (429, {"error_code": "over_request_rate_limit"}, "rate_limited"),
        (400, {"msg": "something else"}, "unknown"),
        (400, "not json", "unknown"),
    ],
)
def test_classify_auth_error(status, body, expected):
    assert classify_auth_error(status, body) == expected


def test_service_headers_for_new_and_legacy_keys():
    assert "Authorization" not in service_headers("sb_secret_abc")
    assert service_headers("eyJhbGciOi.legacy.jwt")["Authorization"] == "Bearer eyJhbGciOi.legacy.jwt"


def test_password_grant_sends_captcha_and_public_key():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["apikey"] = request.headers["apikey"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt"})

    result = run(make_gateway(handler).password_grant("a@b.co", "pw", "tok"))
    assert result.ok and result.session["access_token"] == "at"
    assert seen["url"] == "https://example.supabase.co/auth/v1/token?grant_type=password"
    assert seen["apikey"] == "sb_publishable_x"
    assert seen["body"] == {"email": "a@b.co", "password": "pw", "gotrue_meta_security": {"captcha_token": "tok"}}


def test_password_grant_maps_errors():
    handler = lambda r: httpx.Response(400, json={"error_code": "invalid_credentials"})  # noqa: E731
    result = run(make_gateway(handler).password_grant("a@b.co", "pw", None))
    assert not result.ok and result.error == "invalid_credentials"


def test_record_failure_calls_rpc_with_service_key():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["apikey"] = request.headers["apikey"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, json=[{"failed_count": 0, "locked_until": "2026-12-02T10:15:00+00:00", "just_locked": True}]
        )

    result = run(make_gateway(handler).record_failure("a@b.co", "1.2.3.4"))
    assert seen["path"] == "/rest/v1/rpc/record_login_failure"
    assert seen["apikey"] == "sb_secret_y"
    assert seen["body"] == {"p_email": "a@b.co", "p_ip": "1.2.3.4", "p_max": 5, "p_lock_minutes": 15}
    assert result.just_locked and result.locked_until.year == 2026


def test_lock_status_null_means_unlocked():
    assert run(make_gateway(lambda r: httpx.Response(200, json=None)).lock_status("a@b.co")) is None


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(503),
        lambda r: (_ for _ in ()).throw(httpx.ConnectError("boom")),
        lambda r: httpx.Response(404, json={"message": "function not found"}),
    ],
    ids=["server-error", "network-error", "missing-migration"],
)
def test_rpc_failures_raise_unavailable(handler):
    with pytest.raises(SupabaseUnavailable):
        run(make_gateway(handler).lock_status("a@b.co"))
