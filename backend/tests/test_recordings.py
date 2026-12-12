"""Module 4 recording API (spec 5.1, 5.2): create, audio-complete, video-complete, playback, retry, delete."""

import asyncio
import struct
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.api import recording_routes
from app.core import config
from app.core.auth import AuthenticatedUser, get_current_user
from app.services import analysis_dispatch, r2
from app.services.r2 import R2Storage, StorageUnavailable
from app.services.recordings import parse_wav_header, wav_duration_s
from app.services.supabase_gateway import SupabaseUnavailable

USER = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
DECK = "44444444-4444-4444-8444-444444444444"


def wav_header(seconds=150.0, channels=1, rate=16_000, bits=16, list_chunk=False, data_size=None):
    data = int(seconds * rate * channels * bits // 8)
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)
    extra = struct.pack("<4sI", b"LIST", 4) + b"INFO" if list_chunk else b""
    body = fmt + extra + struct.pack("<4sI", b"data", data if data_size is None else data_size)
    return b"RIFF" + struct.pack("<I", 4 + len(body) + data) + b"WAVE" + body, data


class Store:
    def __init__(self, down=False):
        self.sessions, self.runs, self.down = {}, {}, down
        self.retried, self.retry_ok = [], True
        self.decks = {(DECK, USER)}
        self.used, self.usage_down, self.usage_asked = 0, False, []
        self.environments, self.retry_environment = {}, None

    def _check(self):
        if self.down:
            raise SupabaseUnavailable("down")

    async def analysis_usage_count(self, runner):
        self.usage_asked.append(runner)
        if self.usage_down:
            raise SupabaseUnavailable("down")
        return self.used

    async def get_presentation(self, presentation_id, user_id):
        self._check()
        return {"id": presentation_id} if (presentation_id, user_id) in self.decks else None

    async def insert_session(self, row):
        self._check()
        self.sessions[row["id"]] = dict(row)

    async def get_recording(self, session_id, user_id):
        self._check()
        row = self.sessions.get(session_id)
        return dict(row) if row and row["user_id"] == user_id else None

    async def update_recording(self, session_id, user_id, fields, *, media_status):
        row = self.sessions.get(session_id)
        if not row or row["user_id"] != user_id or row["media_status"] not in media_status:
            return False
        row.update(fields)
        return True

    async def queue_run(self, session_id, user_id, module, environment):
        self.environments[(session_id, module)] = environment
        return self.runs.setdefault((session_id, module), f"run-{len(self.runs) + 1}")

    async def retry_runs(self, session_id, user_id, environment):
        self._check()
        self.retried.append(session_id)
        self.retry_environment = environment
        return [run for (sid, _), run in self.runs.items() if sid == session_id] if self.retry_ok else []

    async def delete_recording(self, session_id, user_id):
        self.sessions.pop(session_id, None)


class Storage:
    def __init__(self, down=False):
        self.objects, self.deleted, self.signed, self.down = {}, [], [], down

    async def presign_put(self, key, content_type, expires_s):
        if self.down:
            raise StorageUnavailable("down")
        self.signed.append((key, content_type, expires_s))
        return {"url": f"https://r2.test/{key}?sig=1", "method": "PUT", "headers": {"Content-Type": content_type},
                "expires_at": datetime(2026, 12, 8, tzinfo=timezone.utc)}

    async def presign_get(self, key, expires_s):
        if self.down:
            raise StorageUnavailable("down")
        self.signed.append((key, "GET", expires_s))
        return {"url": f"https://r2.test/{key}?get=1", "expires_at": datetime(2026, 12, 9, tzinfo=timezone.utc)}

    def put(self, key, content_type, data=b"", size=None):
        self.objects[key] = {"content_type": content_type, "data": data, "size": len(data) if size is None else size}

    async def head(self, key):
        if self.down:
            raise StorageUnavailable("down")
        obj = self.objects.get(key)
        return {"size": obj["size"], "content_type": obj["content_type"]} if obj else None

    async def read_range(self, key, start, end):
        return self.objects[key]["data"][start:end + 1]

    async def delete(self, keys):
        if self.down:
            raise StorageUnavailable("down")
        for key in keys:
            self.deleted.append(key)
            self.objects.pop(key, None)


class Dispatcher:
    def __init__(self):
        self.runs = []

    async def dispatch(self, run_id):
        self.runs.append(run_id)
        return True


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    config.get_settings.cache_clear()
    from app.main import create_app

    store, storage, dispatcher = Store(), Storage(), Dispatcher()
    app = create_app()
    app.dependency_overrides[recording_routes.get_recording_store] = lambda: store
    app.dependency_overrides[r2.get_storage] = lambda: storage
    app.dependency_overrides[analysis_dispatch.get_dispatcher] = lambda: dispatcher
    state = {"user": USER}
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        id=state["user"], email="student@example.com", role="authenticated", claims={})
    monkeypatch.setattr("app.core.auth.verify_supabase_token", lambda token, settings=None: AuthenticatedUser(
        id=state["user"], email="student@example.com", role="authenticated", claims={}))
    client = TestClient(app)
    client.headers.update({"Authorization": "Bearer test"})
    yield client, store, storage, dispatcher, state
    config.get_settings.cache_clear()


BODY = {"title": "Team update", "duration_s": 150.0, "consent": True, "video_mime": "video/mp4", "compressed": True}


def create(client, **changes):
    return client.post("/api/recordings", json={**BODY, **changes})


def upload_audio(storage, session, seconds=150.0, **kw):
    header, size = wav_header(seconds, **kw)
    storage.put(session["audio_key"], "audio/wav", header, size=len(header) + size)


# -- create -------------------------------------------------------------------------

def test_create_makes_a_pending_upload_session_and_two_locked_links(api):
    client, store, storage, _, _ = api
    res = create(client, presentation_id=DECK)
    assert res.status_code == 201
    body = res.json()
    session = store.sessions[body["session_id"]]
    sid = body["session_id"]
    assert session["audio_key"] == f"{USER}/{sid}/audio.wav"
    assert session["video_key"] == f"{USER}/{sid}/video.mp4"
    assert (session["status"], session["media_status"], session["session_type"]) == ("pending", "pending", "upload")
    assert session["recording_consent"] is True and "deleted after 14 days" in session["recording_consent_text"]
    assert session["presentation_id"] == DECK and session["duration_seconds"] == 150.0
    assert session["retention_expires_at"] > session["recording_consent_at"]
    assert storage.signed == [(session["audio_key"], "audio/wav", 900), (session["video_key"], "video/mp4", 900)]
    assert body["audio_upload"]["method"] == "PUT"
    assert body["video_upload"]["headers"] == {"Content-Type": "video/mp4"}


def test_an_uncompressed_original_keeps_its_type_in_the_key(api):
    client, store, _, _, _ = api
    sid = create(client, video_mime="video/quicktime", compressed=False).json()["session_id"]
    assert store.sessions[sid]["video_key"].endswith("/original.mov")


@pytest.mark.parametrize("changes, status, code", [
    ({"consent": False}, 422, "consent_required"),
    ({"duration_s": 600.5}, 422, "too_long"),
    ({"duration_s": 119.4}, 422, "too_short"),
    ({"duration_s": 60.0}, 422, "too_short"),
    ({"title": "  "}, 422, "validation_error"),
    ({"title": "x" * 121}, 422, "validation_error"),
    ({"video_mime": "video/avi"}, 422, "validation_error"),
    ({"video_mime": "video/webm", "compressed": True}, 422, "validation_error"),
    ({"presentation_id": "99999999-9999-4999-8999-999999999999"}, 404, "not_found"),
])
def test_create_refuses_bad_requests(api, changes, status, code):
    client, store, storage, _, _ = api
    res = create(client, **changes)
    assert (res.status_code, res.json()["code"]) == (status, code)
    assert store.sessions == {} and storage.signed == []


def test_lengths_shown_as_two_and_ten_minutes_are_taken(api):
    client, store, _, _, _ = api
    assert create(client, duration_s=119.6).status_code == 201  # the page rounds it to 2:00
    assert create(client, duration_s=600.0).status_code == 201
    assert len(store.sessions) == 2


def test_someone_elses_presentation_is_not_found(api):
    client, _, _, _, state = api
    state["user"] = OTHER
    assert create(client, presentation_id=DECK).json()["detail"] == "We couldn't find that presentation."


def test_outages_are_503(api):
    client, store, storage, _, _ = api
    storage.down = True
    assert create(client).json()["code"] == "storage_unavailable"
    storage.down, store.down = False, True
    assert create(client).json()["code"] == "service_unavailable"


def test_needs_sign_in(api):
    client, *_ = api
    client.headers.pop("Authorization")
    client.app.dependency_overrides.pop(get_current_user)
    assert client.post("/api/recordings", json=BODY).status_code == 401


# -- audio-complete -------------------------------------------------------------------

def test_audio_complete_checks_the_wav_queues_and_dispatches_the_run(api):
    client, store, storage, dispatcher, _ = api
    sid = create(client).json()["session_id"]
    upload_audio(storage, store.sessions[sid], seconds=149.2, list_chunk=True)
    res = client.post(f"/api/recordings/{sid}/audio-complete")
    assert (res.status_code, res.json()) == (202, {"analysis_status": "queued"})
    session = store.sessions[sid]
    assert (session["media_status"], session["status"], session["progress"], session["progress_label"]) == (
        "audio_ready", "processing", 5, "Waiting to start")
    assert session["duration_seconds"] == 149.2 and session["audio_bytes"] > 1_000_000
    assert store.runs == {(sid, "speech"): "run-1"} and dispatcher.runs == ["run-1"]
    # A second call is refused and starts nothing.
    assert client.post(f"/api/recordings/{sid}/audio-complete").json()["code"] == "invalid_state"
    assert dispatcher.runs == ["run-1"]


def test_missing_audio_is_upload_missing_and_keeps_the_session_pending(api):
    client, store, _, dispatcher, _ = api
    sid = create(client).json()["session_id"]
    res = client.post(f"/api/recordings/{sid}/audio-complete")
    assert (res.status_code, res.json()["code"]) == (409, "upload_missing")
    assert store.sessions[sid]["media_status"] == "pending" and dispatcher.runs == []


@pytest.mark.parametrize("kind, status, code", [
    ("too_big", 413, "file_too_large"),
    ("wrong_type", 422, "audio_invalid"),
    ("stereo", 422, "audio_invalid"),
    ("44k", 422, "audio_invalid"),
    ("not_wav", 422, "audio_invalid"),
    ("duration_mismatch", 422, "audio_invalid"),
    ("over_ten_minutes", 422, "too_long"),
    ("under_two_minutes", 422, "too_short"),
])
def test_bad_audio_is_refused_and_deleted(api, kind, status, code):
    client, store, storage, dispatcher, _ = api
    length = {"over_ten_minutes": 600, "under_two_minutes": 120}.get(kind, 150)
    sid = create(client, duration_s=length).json()["session_id"]
    key = store.sessions[sid]["audio_key"]
    if kind == "too_big":
        storage.put(key, "audio/wav", wav_header()[0], size=21 * 1024 * 1024)
    elif kind == "wrong_type":
        upload_audio(storage, store.sessions[sid])
        storage.objects[key]["content_type"] = "audio/mpeg"
    elif kind == "stereo":
        upload_audio(storage, store.sessions[sid], channels=2)
    elif kind == "44k":
        upload_audio(storage, store.sessions[sid], rate=44_100)
    elif kind == "not_wav":
        storage.put(key, "audio/wav", b"ID3" + b"\0" * 100)
    elif kind == "duration_mismatch":
        upload_audio(storage, store.sessions[sid], seconds=140)
    elif kind == "over_ten_minutes":
        upload_audio(storage, store.sessions[sid], seconds=605)
    elif kind == "under_two_minutes":
        upload_audio(storage, store.sessions[sid], seconds=117)
    res = client.post(f"/api/recordings/{sid}/audio-complete")
    assert (res.status_code, res.json()["code"]) == (status, code)
    assert key in storage.deleted and key not in storage.objects
    assert store.sessions[sid]["media_status"] == "pending" and dispatcher.runs == []
    if code == "file_too_large":
        assert res.json()["detail"] == "This file is too large. Try compressing it first."


def test_another_users_recording_is_not_found(api):
    client, store, storage, _, state = api
    sid = create(client).json()["session_id"]
    upload_audio(storage, store.sessions[sid])
    state["user"] = OTHER
    for path in (f"/api/recordings/{sid}/audio-complete", f"/api/recordings/{sid}/video-complete"):
        res = client.post(path)
        assert (res.status_code, res.json()["detail"]) == (404, "We couldn't find that recording.")
    assert client.delete(f"/api/recordings/{sid}").status_code == 404
    assert sid in store.sessions


# -- video-complete --------------------------------------------------------------------

def ready_for_video(client, store, storage, **changes):
    sid = create(client, **changes).json()["session_id"]
    upload_audio(storage, store.sessions[sid])
    client.post(f"/api/recordings/{sid}/audio-complete")
    return sid


def test_video_complete_marks_the_media_ready(api):
    client, store, storage, _, _ = api
    sid = ready_for_video(client, store, storage)
    storage.put(store.sessions[sid]["video_key"], "video/mp4", size=80 * 1024 * 1024)
    assert client.post(f"/api/recordings/{sid}/video-complete").status_code == 200
    assert store.sessions[sid]["media_status"] == "ready"
    assert store.sessions[sid]["video_bytes"] == 80 * 1024 * 1024
    assert client.post(f"/api/recordings/{sid}/video-complete").status_code == 200  # repeat is fine


def test_a_fresh_video_link_only_while_waiting_for_the_video(api):
    client, store, storage, _, _ = api
    sid = create(client).json()["session_id"]
    assert client.post(f"/api/recordings/{sid}/video-link").json()["code"] == "invalid_state"
    upload_audio(storage, store.sessions[sid])
    client.post(f"/api/recordings/{sid}/audio-complete")
    res = client.post(f"/api/recordings/{sid}/video-link")
    assert res.status_code == 200 and res.json()["headers"] == {"Content-Type": "video/mp4"}
    assert storage.signed[-1] == (store.sessions[sid]["video_key"], "video/mp4", 900)


def test_video_before_audio_is_invalid_state(api):
    client, store, storage, _, _ = api
    sid = create(client).json()["session_id"]
    storage.put(store.sessions[sid]["video_key"], "video/mp4", size=10)
    assert client.post(f"/api/recordings/{sid}/video-complete").json()["code"] == "invalid_state"


@pytest.mark.parametrize("changes, size, content_type, code", [
    ({}, 111 * 1024 * 1024, "video/mp4", "file_too_large"),
    ({"video_mime": "video/webm", "compressed": False}, 101 * 1024 * 1024, "video/webm", "file_too_large"),
    ({}, 1000, "video/webm", "video_invalid"),
])
def test_bad_video_is_refused_and_deleted(api, changes, size, content_type, code):
    client, store, storage, _, _ = api
    sid = ready_for_video(client, store, storage, **changes)
    key = store.sessions[sid]["video_key"]
    storage.put(key, content_type, size=size)
    assert client.post(f"/api/recordings/{sid}/video-complete").json()["code"] == code
    assert key in storage.deleted and store.sessions[sid]["media_status"] == "audio_ready"


def test_missing_video_is_upload_missing(api):
    client, store, storage, _, _ = api
    sid = ready_for_video(client, store, storage)
    assert client.post(f"/api/recordings/{sid}/video-complete").json()["code"] == "upload_missing"


# -- delete ------------------------------------------------------------------------------

def test_delete_removes_both_objects_then_the_session(api):
    client, store, storage, _, _ = api
    sid = ready_for_video(client, store, storage)
    keys = [store.sessions[sid]["audio_key"], store.sessions[sid]["video_key"]]
    assert client.delete(f"/api/recordings/{sid}").status_code == 204
    assert sid not in store.sessions and all(k in storage.deleted for k in keys)


def test_delete_keeps_the_session_when_r2_is_down(api):
    client, store, storage, _, _ = api
    sid = create(client).json()["session_id"]
    storage.down = True
    assert client.delete(f"/api/recordings/{sid}").json()["code"] == "storage_unavailable"
    assert sid in store.sessions


# -- playback and retry ---------------------------------------------------------------------

def finished(client, store, storage, media_status="ready", status="report_ready", **fields):
    sid = ready_for_video(client, store, storage)
    store.sessions[sid].update(media_status=media_status, status=status, **fields)
    return sid


def test_playback_gives_a_one_hour_video_link(api):
    client, store, storage, _, _ = api
    sid = finished(client, store, storage)
    res = client.get(f"/api/recordings/{sid}/playback")
    assert res.status_code == 200
    assert res.json()["kind"] == "video" and res.json()["url"].endswith("video.mp4?get=1")
    assert storage.signed[-1] == (store.sessions[sid]["video_key"], "GET", 3600)


def test_playback_falls_back_to_the_audio_without_a_video(api):
    client, store, storage, _, _ = api
    sid = finished(client, store, storage, media_status="audio_ready")
    assert client.get(f"/api/recordings/{sid}/playback").json()["kind"] == "audio"


@pytest.mark.parametrize("fields", [
    {"media_status": "deleted"},
    {"retention_expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()},
])
def test_playback_after_retention_is_gone(api, fields):
    client, store, storage, _, _ = api
    sid = finished(client, store, storage, **fields)
    res = client.get(f"/api/recordings/{sid}/playback")
    assert res.status_code == 410 and res.json()["code"] == "recording_deleted"
    assert "deleted after 14 days" in res.json()["detail"]


def test_playback_errors(api):
    client, store, storage, _, state = api
    pending = create(client).json()["session_id"]
    assert client.get(f"/api/recordings/{pending}/playback").json()["code"] == "invalid_state"
    sid = finished(client, store, storage)
    storage.down = True
    assert client.get(f"/api/recordings/{sid}/playback").json()["code"] == "storage_unavailable"
    state["user"] = OTHER
    assert client.get(f"/api/recordings/{sid}/playback").status_code == 404


def test_retry_requeues_and_dispatches_a_failed_session(api):
    client, store, storage, dispatcher, _ = api
    sid = finished(client, store, storage, status="failed")
    dispatcher.runs.clear()
    res = client.post(f"/api/recordings/{sid}/retry")
    assert res.status_code == 202 and res.json() == {"analysis_status": "queued"}
    assert store.retried == [sid] and dispatcher.runs == [store.runs[(sid, "speech")]]


def test_retry_refusals(api):
    client, store, storage, dispatcher, _ = api
    ready = finished(client, store, storage)
    assert client.post(f"/api/recordings/{ready}/retry").json()["code"] == "invalid_state"
    gone = finished(client, store, storage, status="failed", media_status="deleted")
    assert client.post(f"/api/recordings/{gone}/retry").status_code == 410
    raced = finished(client, store, storage, status="partial_results")
    store.retry_ok = False
    assert client.post(f"/api/recordings/{raced}/retry").json()["code"] == "invalid_state"
    store.down = True
    assert client.post(f"/api/recordings/{raced}/retry").status_code == 503


# -- WAV header and real presigning -------------------------------------------------------

def test_wav_header_parsing():
    header, size = wav_header(10.0, list_chunk=True)
    parsed = parse_wav_header(header)
    assert (parsed.channels, parsed.sample_rate, parsed.bits) == (1, 16_000, 16)
    assert wav_duration_s(parsed, len(header) + size) == 10.0
    streamed, _ = wav_header(10.0, data_size=0xFFFFFFFF)
    assert wav_duration_s(parse_wav_header(streamed), len(streamed) + size) == 10.0
    assert parse_wav_header(b"RIFF\0\0\0\0WAVEdata\0\0\0\0") is None  # data before fmt
    assert parse_wav_header(b"OggS" + b"\0" * 40) is None
    float_fmt = header.replace(struct.pack("<HH", 1, 1), struct.pack("<HH", 3, 1), 1)
    assert parse_wav_header(float_fmt) is None


def test_presigned_put_is_locked_to_key_and_content_type():
    settings = config.Settings(r2_account_id="acct", r2_access_key_id="key", r2_secret_access_key="secret",
                               r2_bucket="bucket")
    link = asyncio.run(R2Storage(settings).presign_put("u/s/audio.wav", "audio/wav", 900))
    url = urlparse(link["url"])
    query = parse_qs(url.query)
    assert url.netloc == "acct.r2.cloudflarestorage.com" and url.path == "/bucket/u/s/audio.wav"
    assert query["X-Amz-Expires"] == ["900"]
    assert "content-type" in query["X-Amz-SignedHeaders"][0].split(";")
    assert link["headers"] == {"Content-Type": "audio/wav"}


def test_presigned_get_is_for_one_key():
    settings = config.Settings(r2_account_id="acct", r2_access_key_id="key", r2_secret_access_key="secret",
                               r2_bucket="bucket")
    link = asyncio.run(R2Storage(settings).presign_get("u/s/video.mp4", 3600))
    url = urlparse(link["url"])
    assert url.path == "/bucket/u/s/video.mp4" and parse_qs(url.query)["X-Amz-Expires"] == ["3600"]
    assert link["expires_at"] > datetime.now(timezone.utc) + timedelta(minutes=59)


def test_storage_without_keys_is_unavailable():
    with pytest.raises(StorageUnavailable):
        asyncio.run(R2Storage(config.Settings(r2_account_id="", r2_access_key_id="")).head("x"))


# -- the Modal monthly allowance (spec 6.1) ---------------------------------------------------

from app.services.recordings import month_resets_at  # noqa: E402


def test_month_resets_at_is_the_first_of_next_month_utc():
    assert month_resets_at(datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)) == datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert month_resets_at(datetime(2026, 2, 3, tzinfo=timezone.utc)) == datetime(2026, 3, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("env, limit", [("dev", 120), ("main", 150)])
def test_the_run_limit_depends_on_the_modal_environment(env, limit):
    assert config.Settings(modal_environment=env).modal_run_limit == limit
    assert config.Settings(modal_environment=env, modal_monthly_run_limit=5).modal_run_limit == 5


def test_create_is_refused_once_the_month_is_used_up(api):
    client, store, storage, _, _ = api
    store.used = 120
    res = create(client)
    assert res.status_code == 429
    body = res.json()
    assert body["code"] == "analysis_busy" and body["resets_at"] == month_resets_at().isoformat()
    assert body["detail"].startswith("Analysis is paused until 1 ")
    assert int(res.headers["Retry-After"]) >= 60
    assert store.sessions == {} and storage.signed == [] and store.usage_asked == ["modal"]
    store.used = 119
    assert create(client).status_code == 201


def test_retry_is_refused_once_the_month_is_used_up(api):
    client, store, storage, dispatcher, _ = api
    sid = finished(client, store, storage, status="failed")
    store.used, dispatcher.runs = 120, []
    assert client.post(f"/api/recordings/{sid}/retry").json()["code"] == "analysis_busy"
    assert store.retried == [] and dispatcher.runs == []


def test_an_unreadable_count_lets_the_upload_through(api):
    client, store, _, _, _ = api
    store.used, store.usage_down = 999, True
    assert create(client).status_code == 201


def test_the_local_runner_has_no_cap(api, monkeypatch):
    client, store, _, _, _ = api
    monkeypatch.setenv("ANALYSIS_RUNNER", "local")
    config.get_settings.cache_clear()
    store.used = 999
    assert create(client).status_code == 201 and store.usage_asked == []
    assert client.get("/api/analysis/usage").json() == {"runner": "local", "used": 999, "limit": None,
                                                         "resets_at": None}


def test_usage_reports_the_month_so_far(api):
    client, store, _, _, _ = api
    store.used = 7
    body = client.get("/api/analysis/usage").json()
    assert datetime.fromisoformat(body.pop("resets_at")) == month_resets_at()
    assert body == {"runner": "modal", "used": 7, "limit": 120}
    store.usage_down = True
    assert client.get("/api/analysis/usage").status_code == 503


# -- runs carry the dispatching environment (each watchdog handles its own) ----------------

@pytest.mark.parametrize("runner, modal_env, expected", [("modal", "dev", "dev"), ("modal", "main", "main"),
                                                         ("local", "main", "local")])
def test_runs_are_stamped_with_the_dispatching_environment(api, monkeypatch, runner, modal_env, expected):
    client, store, storage, dispatcher, _ = api
    monkeypatch.setenv("ANALYSIS_RUNNER", runner)
    monkeypatch.setenv("MODAL_ENVIRONMENT", modal_env)
    config.get_settings.cache_clear()
    sid = finished(client, store, storage, status="failed")
    assert store.environments[(sid, "speech")] == expected
    assert client.post(f"/api/recordings/{sid}/retry").status_code == 202
    assert store.retry_environment == expected
