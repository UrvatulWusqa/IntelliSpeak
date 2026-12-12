"""Recording retention (Module 4 spec 6.14): expired recordings lose their R2 files, then are marked deleted."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.config import Settings
from app.services import retention
from app.services.r2 import StorageUnavailable
from app.services.supabase_gateway import SupabaseGateway

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


class Store:
    """Sessions with media; expired_recordings filters like the gateway's query."""

    def __init__(self, sessions):
        self.sessions = {s["id"]: dict(s) for s in sessions}
        self.asked = []

    async def expired_recordings(self, now, limit):
        self.asked.append(limit)
        due = [s for s in self.sessions.values()
               if s["media_status"] != "deleted" and s["retention_expires_at"] < now]
        return [{k: s[k] for k in ("id", "audio_key", "video_key")}
                for s in sorted(due, key=lambda s: s["retention_expires_at"])[:limit]]

    async def mark_media_deleted(self, session_id):
        row = self.sessions[session_id]
        if row["media_status"] == "deleted":
            return False
        row["media_status"] = "deleted"
        return True


class Storage:
    def __init__(self, fail_on=()):
        self.deleted, self.fail_on = [], set(fail_on)

    async def delete(self, keys):
        keys = [k for k in keys if k]
        if self.fail_on & set(keys):
            raise StorageUnavailable("down")
        self.deleted.extend(keys)


def session(sid, days_left, media_status="ready", video=True):
    return {"id": sid, "media_status": media_status, "retention_expires_at": NOW + timedelta(days=days_left),
            "audio_key": f"u/{sid}/audio.wav", "video_key": f"u/{sid}/video.mp4" if video else None}


def test_expired_recordings_lose_both_files_then_are_marked_deleted():
    store = Store([session("old", -1), session("audio-only", -2, "audio_ready", video=False),
                   session("fresh", 3), session("gone", -5, "deleted")])
    storage = Storage()
    assert run(retention.sweep(store, storage, NOW)) == {"deleted": 2, "failed": 0}
    assert storage.deleted == ["u/audio-only/audio.wav", "u/old/audio.wav", "u/old/video.mp4"]
    assert {k: v["media_status"] for k, v in store.sessions.items()} == {
        "old": "deleted", "audio-only": "deleted", "fresh": "ready", "gone": "deleted"}


def test_an_r2_failure_leaves_the_session_for_the_next_pass():
    store = Store([session("a", -1), session("b", -1)])
    storage = Storage(fail_on={"u/a/video.mp4"})
    assert run(retention.sweep(store, storage, NOW)) == {"deleted": 1, "failed": 1}
    assert store.sessions["a"]["media_status"] == "ready"  # never marked deleted while its files may exist
    storage.fail_on.clear()
    assert run(retention.sweep(store, storage, NOW)) == {"deleted": 1, "failed": 0}
    assert store.sessions["a"]["media_status"] == "deleted"


def test_many_expired_recordings_are_handled_in_batches():
    store = Store([session(f"s{i}", -1 - i) for i in range(7)])
    assert run(retention.sweep(store, Storage(), NOW, batch=3)) == {"deleted": 7, "failed": 0}
    assert store.asked == [3, 3, 3, 3]


def test_a_second_machine_finds_nothing_left():
    store = Store([session("a", -1)])
    run(retention.sweep(store, Storage(), NOW))
    assert run(retention.sweep(store, Storage(), NOW)) == {"deleted": 0, "failed": 0}


def test_a_failing_pass_is_logged_and_the_task_keeps_going(caplog, monkeypatch):
    class Broken(Store):
        async def expired_recordings(self, now, limit):
            raise RuntimeError("database down")

    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(retention.asyncio, "sleep", sleep)
    with caplog.at_level(logging.WARNING, logger=retention.__name__), pytest.raises(asyncio.CancelledError):
        run(retention.retention_forever(Broken([]), Storage()))
    assert sleeps == [3600, 3600]
    assert [r.getMessage() for r in caplog.records] == ["retention pass failed error=RuntimeError"] * 2


# -- the gateway's queries ------------------------------------------------------------------

SETTINGS = Settings(supabase_url="https://example.supabase.co", supabase_anon_key="sb_publishable_x",
                    supabase_service_role_key="sb_secret_y")


def gateway(reply):
    seen = []

    def handler(request):
        seen.append(request)
        return reply

    return SupabaseGateway(SETTINGS, client=httpx.AsyncClient(transport=httpx.MockTransport(handler))), seen


def test_expired_recordings_asks_for_stored_uploads_past_their_date():
    gw, seen = gateway(httpx.Response(200, json=[{"id": "s1", "audio_key": "a", "video_key": None}]))
    assert run(gw.expired_recordings(NOW, 50)) == [{"id": "s1", "audio_key": "a", "video_key": None}]
    params = seen[0].url.params
    assert params["retention_expires_at"] == "lt.2026-12-24T12:00:00Z"
    assert (params["media_status"], params["session_type"], params["limit"]) == ("neq.deleted", "eq.upload", "50")


def test_mark_media_deleted_only_changes_rows_not_yet_deleted():
    gw, seen = gateway(httpx.Response(200, json=[{"id": "s1"}]))
    assert run(gw.mark_media_deleted("s1")) is True
    assert seen[0].method == "PATCH" and seen[0].url.params["media_status"] == "neq.deleted"
    assert json.loads(seen[0].content) == {"media_status": "deleted"}
    gw, _ = gateway(httpx.Response(200, json=[]))
    assert run(gw.mark_media_deleted("s1")) is False


# -- start-up ------------------------------------------------------------------------------

def test_the_task_starts_with_the_backend_only_when_enabled_and_configured(monkeypatch):
    from app import main

    started = []

    async def fake(*args):
        started.append(True)
        await asyncio.sleep(3600)

    monkeypatch.setattr(main, "retention_forever", fake)
    for key, value in {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "sb_secret_test",
                       "R2_ACCOUNT_ID": "acct", "R2_ACCESS_KEY_ID": "id", "R2_SECRET_ACCESS_KEY": "secret"}.items():
        monkeypatch.setenv(key, value)
    for enabled, expected in (("false", []), ("true", [True])):
        monkeypatch.setenv("RETENTION_ENABLED", enabled)
        config.get_settings.cache_clear()
        started.clear()
        try:
            with TestClient(main.create_app()):
                pass
        finally:
            config.get_settings.cache_clear()
        assert started == expected
