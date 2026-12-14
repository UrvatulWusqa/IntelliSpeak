"""Daily AI limits in Python (spec 6.10). The SQL side is tested in tests/db/."""

import asyncio
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from app.api.errors import AppError
from app.core.config import Settings
from app.schemas.content import PointsOut
from app.services.content import quota
from app.services.llm.fake_gateway import FakeGateway
from app.services.llm.gemini_gateway import AIError
from app.services.supabase_gateway import QuotaExceeded, SupabaseUnavailable

UTC = timezone.utc
SETTINGS = Settings(user_daily_generations=5, user_daily_refines=15, project_daily_requests=200)


def utc(*args):
    return datetime(*args, tzinfo=UTC)


# -- Window: midnight to midnight Pacific time --------------------------------


@pytest.mark.parametrize(
    "now, start, reset",
    [
        # Winter (PST, UTC-8): midnight Pacific is 08:00 UTC.
        (utc(2026, 1, 15, 12, 0), utc(2026, 1, 15, 8, 0), utc(2026, 1, 16, 8, 0)),
        # Just before midnight Pacific still belongs to the previous day.
        (utc(2026, 1, 15, 7, 59), utc(2026, 1, 14, 8, 0), utc(2026, 1, 15, 8, 0)),
        # Summer (PDT, UTC-7): midnight Pacific is 07:00 UTC.
        (utc(2026, 7, 15, 12, 0), utc(2026, 7, 15, 7, 0), utc(2026, 7, 16, 7, 0)),
        # Spring forward (8 March 2026): a 23-hour day, from PST midnight to PDT midnight.
        (utc(2026, 3, 8, 12, 0), utc(2026, 3, 8, 8, 0), utc(2026, 3, 9, 7, 0)),
        # Fall back (1 November 2026): a 25-hour day, from PDT midnight to PST midnight.
        (utc(2026, 11, 1, 12, 0), utc(2026, 11, 1, 7, 0), utc(2026, 11, 2, 8, 0)),
    ],
    ids=["pst", "pst-before-midnight", "pdt", "spring-forward", "fall-back"],
)
def test_window_follows_pacific_midnight(now, start, reset):
    assert quota.window_start(now) == start
    assert quota.resets_at(now) == reset


def test_reset_is_1pm_in_winter_and_noon_in_summer_in_pakistan():
    # FR2.8.2: the browser shows the reset in local time; Pakistan has no daylight saving.
    karachi = ZoneInfo("Asia/Karachi")
    assert quota.resets_at(utc(2026, 1, 15, 12, 0)).astimezone(karachi).hour == 13
    assert quota.resets_at(utc(2026, 7, 15, 12, 0)).astimezone(karachi).hour == 12


def test_every_kind_has_a_bucket():
    assert quota.KIND_BUCKET == {
        "outline": "generation",
        "script": "generation",
        "import_script": "generation",
        "refine": "refine",
        "points": "refine",
    }


# -- Reserve, call, settle ------------------------------------------------------


class Store:
    def __init__(self, refuse=None, down=False):
        self.refuse = refuse
        self.down = down
        self.reserved = []
        self.settled = []
        self.counts = {}

    async def reserve_ai_quota(self, **kwargs):
        if self.down:
            raise SupabaseUnavailable("down")
        if self.refuse:
            raise QuotaExceeded(self.refuse)
        self.reserved.append(kwargs)
        return len(self.reserved)

    async def settle_ai_usage(self, usage_id, **fields):
        self.settled.append({"id": usage_id, **fields})

    async def ai_usage_counts(self, user_id, window_start):
        if self.down:
            raise SupabaseUnavailable("down")
        return self.counts


NOW = utc(2026, 1, 15, 12, 0)


def run_points(store, fake):
    return asyncio.run(
        quota.run_ai(
            store, fake, SETTINGS, user_id="user-1", kind="points", now=NOW,
            model="chat-model", system="s", contents=["script"], schema=PointsOut,
            temperature=0.3, max_output_tokens=512, timeout_s=20,
        )
    )


def test_run_ai_reserves_then_settles_ok():
    store = Store()
    fake = FakeGateway()
    fake.queue("points", {"talking_points": ["A", "B", "C"]})
    result = run_points(store, fake)
    assert result.parsed.talking_points == ["A", "B", "C"]
    assert store.reserved == [
        {
            "user_id": "user-1",
            "kind": "points",
            "bucket": "refine",
            "user_limit": 15,
            "project_limit": 200,
            "window_start": utc(2026, 1, 15, 8, 0),
        }
    ]
    assert store.settled == [
        {
            "id": 1, "status": "ok", "counted": True, "model": "fake:chat-model",
            "input_tokens": 0, "output_tokens": 0, "latency_ms": 0, "gemini_requests": 1,
        }
    ]


@pytest.mark.parametrize(
    "code, http, status",
    [
        ("ai_unavailable", 503, "error"),
        ("ai_bad_output", 502, "error"),
        ("content_blocked", 422, "blocked"),
        ("ai_busy", 429, "busy"),
    ],
)
def test_gemini_failures_are_refunded(code, http, status):
    store = Store()
    fake = FakeGateway()
    fake.queue("points", AIError(code, requests=2))
    with pytest.raises(AppError) as exc:
        run_points(store, fake)
    assert (exc.value.status, exc.value.code) == (http, code)
    settled = store.settled[0]
    assert (settled["counted"], settled["status"], settled["gemini_requests"]) == (False, status, 2)
    if code == "ai_busy":
        assert exc.value.extra["resets_at"] == "2026-01-16T08:00:00+00:00"


def test_unexpected_errors_are_refunded_and_re_raised():
    class Broken:
        async def generate_json(self, **_):
            raise RuntimeError("bug")

    store = Store()
    with pytest.raises(RuntimeError):
        run_points(store, Broken())
    assert store.settled[0]["counted"] is False


def test_user_limit_reached_is_429_with_reset_time():
    store = Store(refuse="user")
    fake = FakeGateway()
    with pytest.raises(AppError) as exc:
        run_points(store, fake)
    err = exc.value
    assert (err.status, err.code) == (429, "ai_quota_exceeded")
    assert err.extra == {"resets_at": "2026-01-16T08:00:00+00:00", "bucket": "refine"}
    assert err.headers == {"Retry-After": str(20 * 3600)}
    assert "refine messages" in err.detail
    assert fake.calls == []  # Gemini is never called


def test_project_limit_reached_is_ai_busy():
    with pytest.raises(AppError) as exc:
        run_points(Store(refuse="project"), FakeGateway())
    assert (exc.value.status, exc.value.code) == (429, "ai_busy")
    assert exc.value.extra["resets_at"] == "2026-01-16T08:00:00+00:00"


def test_database_down_is_service_unavailable():
    with pytest.raises(AppError) as exc:
        run_points(Store(down=True), FakeGateway())
    assert (exc.value.status, exc.value.code) == (503, "service_unavailable")


def test_get_usage_reports_both_buckets():
    store = Store()
    store.counts = {"generation": 2}
    body = asyncio.run(quota.get_usage(store, SETTINGS, user_id="user-1", now=NOW))
    reset = utc(2026, 1, 16, 8, 0)
    assert body == {
        "generation": {"used": 2, "limit": 5, "resets_at": reset},
        "refine": {"used": 0, "limit": 15, "resets_at": reset},
        "invalid_briefs": {"used": 0, "limit": 5, "resets_at": reset},
    }
