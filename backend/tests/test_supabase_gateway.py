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


def test_retry_runs_calls_the_job_function():
    seen = []

    def handler(request):
        seen.append((request.url.path, request.content))
        return httpx.Response(200, json=["run-1"])

    assert run(make_gateway(handler).retry_runs("s1", "u1", "main")) == ["run-1"]
    assert seen[0][0] == "/rest/v1/rpc/retry_session_runs"
    assert json.loads(seen[0][1]) == {"p_session": "s1", "p_user": "u1", "p_environment": "main"}
    assert run(make_gateway(lambda r: httpx.Response(200, json=[])).retry_runs("s1", "u1", "dev")) == []


def test_queue_run_stamps_the_environment():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(201, json=[{"id": "run-1"}])

    assert run(make_gateway(handler).queue_run("s1", "u1", "speech", "main")) == "run-1"
    assert seen == [{"session_id": "s1", "user_id": "u1", "module": "speech", "environment": "main"}]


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


SETTLE = {"status": "ok", "counted": True, "model": "m", "input_tokens": 9100, "output_tokens": 3000,
          "latency_ms": 1200, "gemini_requests": 1}


def test_settle_sends_images_sent_only_when_given():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(204)

    gateway = make_gateway(handler)
    run(gateway.settle_ai_usage(7, **SETTLE))
    run(gateway.settle_ai_usage(7, **SETTLE, images_sent=3))
    assert "images_sent" not in bodies[0] and bodies[1]["images_sent"] == 3


def test_settle_still_works_before_the_images_column_exists():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "images_sent" in body:
            return httpx.Response(400, json={"code": "PGRST204", "message": "Could not find the 'images_sent' column"})
        return httpx.Response(204)

    run(make_gateway(handler).settle_ai_usage(7, **SETTLE, images_sent=3))
    assert len(bodies) == 2 and bodies[1] == SETTLE


def test_import_extracted_reads_the_committed_import():
    seen = {}

    def handler(request):
        seen.update(dict(request.url.params))
        return httpx.Response(200, json=[{"extracted": [{"position": 1, "blocks": ["a"]}]}])

    assert run(make_gateway(handler).import_extracted("p1")) == [{"position": 1, "blocks": ["a"]}]
    assert (seen["presentation_id"], seen["status"], seen["limit"]) == ("eq.p1", "eq.committed", "1")


# -- Coaching (spec 6.9) ----------------------------------------------------------

def test_coaching_reads_use_the_right_filters():
    seen = []

    def handler(request):
        seen.append((request.url.path, dict(request.url.params)))
        return httpx.Response(200, json=[])

    gateway = make_gateway(handler)
    run(gateway.latest_analysis("u1"))
    run(gateway.catalog_ids(["steady_pace", "pausing"], "beginner"))
    run(gateway.user_exercises("u1"))
    (path, analysis), (_, catalog), (_, exercises) = seen
    assert path == "/rest/v1/analysis_results"
    assert (analysis["user_id"], analysis["status"], analysis["order"]) == ("eq.u1", "eq.completed", "created_at.desc")
    assert analysis["module"] == "in.(speech,body_language,facial,content)"
    assert (catalog["focus_area"], catalog["skill_levels"], catalog["active"]) == \
        ("in.(steady_pace,pausing)", "cs.{beginner}", "eq.true")
    assert "exercise_catalog(" in exercises["select"]


def test_save_focus_areas_calls_the_rpc():
    seen = {}

    def handler(request):
        seen.update(path=request.url.path, body=json.loads(request.content))
        return httpx.Response(204)

    run(make_gateway(handler).save_focus_areas("u1", ["pausing"], "profile", "h", "advanced"))
    assert seen == {"path": "/rest/v1/rpc/save_focus_areas", "body": {
        "p_user": "u1", "p_areas": ["pausing"], "p_source": "profile", "p_hash": "h", "p_level": "advanced"}}


@pytest.mark.parametrize("message", ["not_found", "invalid_state", "no_more_exercises"])
def test_assign_more_maps_refusals(message):
    from app.services.supabase_gateway import JobRefused

    gateway = make_gateway(lambda r: httpx.Response(400, json={"code": "P0001", "message": message}))
    with pytest.raises(JobRefused) as exc:
        run(gateway.assign_more_exercises("u1", "pausing", "beginner"))
    assert exc.value.code == message


def test_assign_more_returns_the_count_and_other_failures_are_unavailable():
    assert run(make_gateway(lambda r: httpx.Response(200, json=3)).assign_more_exercises("u1", "pausing", "beginner")) == 3
    with pytest.raises(SupabaseUnavailable):
        run(make_gateway(lambda r: httpx.Response(500, json={"message": "boom"}))
            .assign_more_exercises("u1", "pausing", "beginner"))


def test_record_invalid_brief_calls_the_rpc_and_maps_the_limit():
    from datetime import datetime, timezone

    from app.services.supabase_gateway import QuotaExceeded

    seen = {}
    window = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)

    def handler(request):
        seen.update(path=request.url.path, body=json.loads(request.content),
                    key=request.headers.get("apikey"))
        return httpx.Response(200, json=42)

    assert run(make_gateway(handler).record_invalid_brief(user_id="u1", user_limit=5, window_start=window)) == 42
    assert seen == {"path": "/rest/v1/rpc/record_invalid_brief", "key": "sb_secret_y",
                    "body": {"p_user": "u1", "p_limit": 5, "p_window_start": window.isoformat()}}

    refused = make_gateway(lambda r: httpx.Response(400, json={"code": "P0001", "message": "user_quota"}))
    with pytest.raises(QuotaExceeded) as exc:
        run(refused.record_invalid_brief(user_id="u1", user_limit=5, window_start=window))
    assert exc.value.scope == "user"
    with pytest.raises(SupabaseUnavailable):
        run(make_gateway(lambda r: httpx.Response(500, json={"message": "boom"}))
            .record_invalid_brief(user_id="u1", user_limit=5, window_start=window))
