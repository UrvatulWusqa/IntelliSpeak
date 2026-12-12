"""Module 4 upload path (spec 5.1, 5.2 and 9).

1. ``create``: checks consent, length and the reference script, creates the
   upload session and returns two presigned PUT links (audio, video).
2. ``audio_complete``: checks the WAV (HEAD, then its header), queues the
   speech run and hands it to the runner. Analysis starts while the video is
   still uploading.
3. ``video_complete``: checks the video and marks the media ready.
4. ``delete``: removes both objects, then the session (Cancel, or delete).
5. ``playback``: a one-hour viewing link for the report, video if stored, else audio.
6. ``retry``: re-queues failed runs while the audio is still stored.

A file that fails a check is deleted from R2 straight away. Logs carry ids,
sizes and error codes only.
"""

from __future__ import annotations

import logging
import struct
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple, Protocol
from uuid import uuid4

from app.api.errors import AppError
from app.core.config import Settings
from app.services.analysis_dispatch import Dispatcher
from app.services.r2 import RecordingStorage, StorageUnavailable
from app.services.supabase_gateway import SupabaseUnavailable

logger = logging.getLogger(__name__)

MAX_SECONDS = 600
MIN_SECONDS = 120   # shorter talks give too little speech to measure pace, pauses and voice
LENGTH_GRACE_S = 0.5  # what the Upload page shows as 2:00 (it rounds) is accepted
UPLOAD_LINK_S = 15 * 60
PLAYBACK_LINK_S = 60 * 60
SAMPLE_RATE = 16_000
AUDIO_MAX_BYTES = 20 * 1024 * 1024          # 10 min of 16 kHz 16-bit mono is 19.2 MB
VIDEO_MAX_COMPRESSED = 110 * 1024 * 1024     # 720p H.264 from the browser
VIDEO_MAX_ORIGINAL = 100 * 1024 * 1024       # fallback when the browser can't compress (FR7.2)
DURATION_TOLERANCE_S = 2.0
HEADER_BYTES = 4096                          # enough for RIFF, fmt and any LIST chunk before data
VIDEO_EXT = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}
EXT_MIME = {ext: mime for mime, ext in VIDEO_EXT.items()}

# Recording-specific wording for codes Module 2 also uses (spec 5.3).
MESSAGES = {
    "not_found": "We couldn't find that recording.",
    "presentation_not_found": "We couldn't find that presentation.",
    "file_too_large": "This file is too large. Try compressing it first.",
}


class RecordingStore(Protocol):
    async def get_presentation(self, presentation_id: str, user_id: str) -> dict[str, Any] | None: ...
    async def insert_session(self, row: dict[str, Any]) -> None: ...
    async def get_recording(self, session_id: str, user_id: str) -> dict[str, Any] | None: ...
    async def update_recording(self, session_id: str, user_id: str, fields: dict[str, Any], *,
                               media_status: tuple[str, ...]) -> bool: ...
    async def queue_run(self, session_id: str, user_id: str, module: str, environment: str) -> str: ...
    async def retry_runs(self, session_id: str, user_id: str, environment: str) -> list[str]: ...
    async def analysis_usage_count(self, runner: str) -> int: ...
    async def delete_recording(self, session_id: str, user_id: str) -> None: ...


def deleted_message(settings: Settings) -> str:
    return (f"This recording was deleted after {settings.recording_retention_days} days. "
            "Your scores and report are kept.")


def consent_text(settings: Settings) -> str:
    return (f"Only you can see this recording. It's deleted after {settings.recording_retention_days} days; "
            "your scores and report are kept.")


# -- WAV header (spec 5.2) ------------------------------------------------------------

class WavHeader(NamedTuple):
    channels: int
    sample_rate: int
    bits: int
    data_offset: int
    data_size: int


def parse_wav_header(head: bytes) -> WavHeader | None:
    """Reads a RIFF/WAVE header, walking chunks so a LIST chunk before ``data`` is fine.

    Returns None when the bytes aren't PCM WAV. A streaming writer may leave
    the data size as 0 or 0xFFFFFFFF; the caller then uses the object size.
    """
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return None
    fmt = None
    pos = 12
    while pos + 8 <= len(head):
        chunk_id, size = head[pos:pos + 4], struct.unpack_from("<I", head, pos + 4)[0]
        body = pos + 8
        if chunk_id == b"fmt ":
            if body + 16 > len(head):
                return None
            audio_format, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", head, body)
            if audio_format == 0xFFFE and size >= 40 and body + 26 <= len(head):  # WAVE_FORMAT_EXTENSIBLE
                audio_format = struct.unpack_from("<H", head, body + 24)[0]
            if audio_format != 1:
                return None
            fmt = (channels, rate, bits)
        elif chunk_id == b"data":
            if fmt is None:
                return None
            return WavHeader(*fmt, body, size)
        pos = body + size + (size & 1)
    return None


def wav_duration_s(header: WavHeader, object_size: int) -> float:
    available = max(object_size - header.data_offset, 0)
    data = header.data_size if 0 < header.data_size < 0xFFFFFFFF else available
    data = min(data, available)
    return data / (header.sample_rate * header.channels * (header.bits // 8))


# -- endpoints -----------------------------------------------------------------------

def _keys(user_id: str, session_id: str, video_mime: str, compressed: bool) -> tuple[str, str]:
    base = f"{user_id}/{session_id}"
    # The key records whether the browser compressed the video, which sets its size limit.
    name = "video" if compressed else "original"
    return f"{base}/audio.wav", f"{base}/{name}.{VIDEO_EXT[video_mime]}"


def _video_rules(video_key: str) -> tuple[str, int]:
    name, _, ext = video_key.rsplit("/", 1)[-1].partition(".")
    return EXT_MIME[ext], VIDEO_MAX_COMPRESSED if name == "video" else VIDEO_MAX_ORIGINAL


def month_resets_at(now: datetime | None = None) -> datetime:
    """Midnight UTC on the first day of next month, when the Modal allowance starts again."""
    now = now or datetime.now(timezone.utc)
    year, month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return datetime(year, month, 1, tzinfo=timezone.utc)


async def usage(store: RecordingStore, settings: Settings) -> dict[str, Any]:
    """This month's analyses for the Upload page (GET /analysis/usage). The local runner has no cap."""
    runner = settings.analysis_runner
    try:
        used = await store.analysis_usage_count(runner)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    capped = runner == "modal"
    return {"runner": runner, "used": used, "limit": settings.modal_run_limit if capped else None,
            "resets_at": month_resets_at().isoformat() if capped else None}


async def check_allowance(store: RecordingStore, settings: Settings) -> None:
    """429 analysis_busy once this month's Modal runs reach the cap (spec 6.1). If the count
    can't be read, the upload goes ahead (logged): the cap guards the budget, and a
    database that is really down fails the next step anyway."""
    if settings.analysis_runner != "modal":
        return
    try:
        used = await store.analysis_usage_count("modal")
    except SupabaseUnavailable as exc:
        logger.warning("analysis allowance unreadable, allowing error=%s", type(exc).__name__)
        return
    if used < settings.modal_run_limit:
        return
    resets = month_resets_at()
    wait = max(60, int((resets - datetime.now(timezone.utc)).total_seconds()))
    logger.warning("analysis allowance reached used=%d limit=%d", used, settings.modal_run_limit)
    raise AppError(429, "analysis_busy",
                   f"Analysis is paused until {resets.day} {resets:%B}, when the monthly allowance resets.",
                   extra={"resets_at": resets.isoformat()}, headers={"Retry-After": str(wait)})


async def create(store: RecordingStore, storage: RecordingStorage, settings: Settings, *, user_id: str,
                 request: Any) -> dict[str, Any]:
    if not request.consent:
        raise AppError(422, "consent_required")
    if request.duration_s > MAX_SECONDS:
        raise AppError(422, "too_long")
    if request.duration_s < MIN_SECONDS - LENGTH_GRACE_S:
        raise AppError(422, "too_short")
    await check_allowance(store, settings)
    presentation_id = str(request.presentation_id) if request.presentation_id else None
    try:
        if presentation_id and not await store.get_presentation(presentation_id, user_id):
            raise AppError(404, "not_found", MESSAGES["presentation_not_found"])
        session_id = str(uuid4())
        audio_key, video_key = _keys(user_id, session_id, request.video_mime, request.compressed)
        audio_upload = await storage.presign_put(audio_key, "audio/wav", UPLOAD_LINK_S)
        video_upload = await storage.presign_put(video_key, request.video_mime, UPLOAD_LINK_S)
        now = datetime.now(timezone.utc)
        await store.insert_session({
            "id": session_id, "user_id": user_id, "title": request.title, "session_type": "upload",
            "status": "pending", "presentation_id": presentation_id,
            "recording_consent": True, "recording_consent_at": now.isoformat(),
            "recording_consent_text": consent_text(settings),
            "duration_seconds": round(request.duration_s, 2), "media_status": "pending",
            "audio_key": audio_key, "video_key": video_key,
            "retention_expires_at": (now + timedelta(days=settings.recording_retention_days)).isoformat(),
            "progress": 0, "progress_label": "Uploading",
        })
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    except StorageUnavailable as exc:
        logger.warning("presign failed user=%s error=%s", user_id, exc)
        raise AppError(503, "storage_unavailable") from exc
    logger.info("recording created session=%s duration_s=%.1f compressed=%s", session_id, request.duration_s,
                request.compressed)
    return {"session_id": session_id, "audio_upload": audio_upload, "video_upload": video_upload}


async def _recording(store: RecordingStore, session_id: str, user_id: str) -> dict[str, Any]:
    try:
        session = await store.get_recording(session_id, user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if session is None:
        raise AppError(404, "not_found", MESSAGES["not_found"])
    return session


async def _reject(storage: RecordingStorage, key: str, session_id: str, code: str, status: int) -> AppError:
    logger.info("upload rejected session=%s code=%s", session_id, code)
    try:
        await storage.delete([key])
    except StorageUnavailable:
        logger.warning("could not delete a rejected upload session=%s", session_id)
    detail = MESSAGES.get(code) if code == "file_too_large" else None
    return AppError(status, code, detail)


async def audio_complete(store: RecordingStore, storage: RecordingStorage, dispatcher: Dispatcher,
                         settings: Settings, *, user_id: str, session_id: str) -> dict[str, str]:
    session = await _recording(store, session_id, user_id)
    if session["media_status"] != "pending":
        raise AppError(409, "invalid_state")
    key = session["audio_key"]
    try:
        head = await storage.head(key)
        if head is None:
            raise AppError(409, "upload_missing")
        if head["size"] > AUDIO_MAX_BYTES:
            raise await _reject(storage, key, session_id, "file_too_large", 413)
        if head["content_type"].split(";")[0].strip().lower() != "audio/wav":
            raise await _reject(storage, key, session_id, "audio_invalid", 422)
        header = parse_wav_header(await storage.read_range(key, 0, min(HEADER_BYTES, head["size"]) - 1))
        if header is None or (header.channels, header.sample_rate, header.bits) != (1, SAMPLE_RATE, 16):
            raise await _reject(storage, key, session_id, "audio_invalid", 422)
        seconds = wav_duration_s(header, head["size"])
        expected = float(session["duration_seconds"] or 0)
        if seconds > MAX_SECONDS + DURATION_TOLERANCE_S:
            raise await _reject(storage, key, session_id, "too_long", 422)
        if seconds < MIN_SECONDS - LENGTH_GRACE_S - DURATION_TOLERANCE_S:
            raise await _reject(storage, key, session_id, "too_short", 422)
        if abs(seconds - expected) > DURATION_TOLERANCE_S:
            raise await _reject(storage, key, session_id, "audio_invalid", 422)
    except StorageUnavailable as exc:
        raise AppError(503, "storage_unavailable") from exc

    try:
        # The run is created first: it can't be claimed until media_status is audio_ready.
        run_id = await store.queue_run(session_id, user_id, "speech", settings.run_environment)
        moved = await store.update_recording(session_id, user_id, {
            "media_status": "audio_ready", "audio_bytes": head["size"], "status": "processing",
            "progress": 5, "progress_label": "Waiting to start",
            "duration_seconds": round(min(seconds, MAX_SECONDS), 2),
        }, media_status=("pending",))
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if not moved:
        raise AppError(409, "invalid_state")
    logger.info("audio accepted session=%s run=%s bytes=%d seconds=%.1f", session_id, run_id, head["size"], seconds)
    await dispatcher.dispatch(run_id)
    return {"analysis_status": "queued"}


async def video_link(store: RecordingStore, storage: RecordingStorage, *, user_id: str,
                     session_id: str) -> dict[str, Any]:
    """A fresh 15-minute video link, for when compressing outlasted the first one."""
    session = await _recording(store, session_id, user_id)
    if session["media_status"] != "audio_ready":
        raise AppError(409, "invalid_state")
    mime, _ = _video_rules(session["video_key"])
    try:
        return await storage.presign_put(session["video_key"], mime, UPLOAD_LINK_S)
    except StorageUnavailable as exc:
        raise AppError(503, "storage_unavailable") from exc


async def video_complete(store: RecordingStore, storage: RecordingStorage, *, user_id: str,
                         session_id: str) -> None:
    session = await _recording(store, session_id, user_id)
    if session["media_status"] == "ready":
        return
    if session["media_status"] != "audio_ready":
        raise AppError(409, "invalid_state")
    key = session["video_key"]
    mime, limit = _video_rules(key)
    try:
        head = await storage.head(key)
        if head is None:
            raise AppError(409, "upload_missing")
        if head["size"] > limit:
            raise await _reject(storage, key, session_id, "file_too_large", 413)
        if head["content_type"].split(";")[0].strip().lower() != mime:
            raise await _reject(storage, key, session_id, "video_invalid", 422)
    except StorageUnavailable as exc:
        raise AppError(503, "storage_unavailable") from exc
    try:
        moved = await store.update_recording(session_id, user_id, {"media_status": "ready", "video_bytes": head["size"]},
                                             media_status=("audio_ready",))
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if not moved:
        raise AppError(409, "invalid_state")
    logger.info("video accepted session=%s bytes=%d", session_id, head["size"])


def _media_gone(session: dict[str, Any]) -> bool:
    """Deleted by the retention task, or past its date and about to be."""
    if session.get("media_status") == "deleted":
        return True
    expires = session.get("retention_expires_at")
    if not expires:
        return False
    try:
        when = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
    except ValueError:
        return False
    return when <= datetime.now(timezone.utc)


async def playback(store: RecordingStore, storage: RecordingStorage, settings: Settings, *, user_id: str,
                   session_id: str) -> dict[str, Any]:
    session = await _recording(store, session_id, user_id)
    if _media_gone(session):
        raise AppError(410, "recording_deleted", deleted_message(settings))
    if session["media_status"] == "ready":
        key, kind = session["video_key"], "video"
    elif session["media_status"] == "audio_ready":  # the video never arrived: play the audio (spec 11.1)
        key, kind = session["audio_key"], "audio"
    else:
        raise AppError(409, "invalid_state")
    try:
        link = await storage.presign_get(key, PLAYBACK_LINK_S)
    except StorageUnavailable as exc:
        raise AppError(503, "storage_unavailable") from exc
    return {**link, "kind": kind}


async def retry(store: RecordingStore, dispatcher: Dispatcher, settings: Settings, *, user_id: str,
                session_id: str) -> dict[str, str]:
    session = await _recording(store, session_id, user_id)
    if _media_gone(session):
        raise AppError(410, "recording_deleted", deleted_message(settings))
    if session["status"] not in ("failed", "partial_results"):
        raise AppError(409, "invalid_state")
    await check_allowance(store, settings)
    try:
        run_ids = await store.retry_runs(session_id, user_id, settings.run_environment)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if not run_ids:
        raise AppError(409, "invalid_state")
    for run_id in run_ids:
        await dispatcher.dispatch(run_id)
    logger.info("analysis retried session=%s runs=%d", session_id, len(run_ids))
    return {"analysis_status": "queued"}


async def delete(store: RecordingStore, storage: RecordingStorage, *, user_id: str, session_id: str) -> None:
    session = await _recording(store, session_id, user_id)
    try:
        await storage.delete([session["audio_key"], session["video_key"]])
    except StorageUnavailable as exc:
        raise AppError(503, "storage_unavailable") from exc
    try:
        await store.delete_recording(session_id, user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    logger.info("recording deleted session=%s", session_id)
