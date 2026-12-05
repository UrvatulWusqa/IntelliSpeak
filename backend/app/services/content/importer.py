"""PPTX import (spec 6.7, FR2.5): analyze, commit, replace, slide images, clean-up.

The browser uploads the file to ``presentation-uploads/{user_id}/{uuid}.pptx``
(or ``.ppt``) and calls ``analyze``, which checks it, converts an old .ppt with
LibreOffice when it can, and saves the extracted text on an import row.
``commit`` turns that row into a presentation in one database call, moves the
file to ``{user_id}/{presentation_id}/original.pptx``, and starts the script
job (mode ai) and slide rendering in the background. Rendering never blocks an
import: if it fails the deck keeps its text previews and offers Retry.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import BackgroundTasks
from fastapi.concurrency import run_in_threadpool

from app.api.errors import AppError
from app.core.config import Settings
from app.services.content import quota, script_job
from app.services.content.converter import ConversionError, SlideConverter
from app.services.content.editor import IMAGES_BUCKET, UPLOADS_BUCKET
from app.services.content.outline import get_owned_presentation
from app.services.content.pptx_export import PPTX_MIME
from app.services.content.pptx_extractor import (
    MAX_BYTES, ImportRejected, check_pptx, extract, extension, hidden_flags, open_deck, preview, slide_blocks, sniff,
)
from app.services.content.script_job import cut
from app.services.llm.gemini_gateway import LLMGateway
from app.services.supabase_gateway import FileMissing, JobRefused, QuotaExceeded, SupabaseUnavailable

logger = logging.getLogger(__name__)

# HTTP status per rejection code (spec 5.3).
REJECTION_STATUS = {
    "file_too_large": 413,
    "file_type_invalid": 415,
    "legacy_ppt": 415,
    "file_encrypted": 422,
    "file_corrupt": 422,
    "too_many_slides": 422,
    "no_text_found": 422,
    "conversion_failed": 422,
}

UPLOAD_MISSING = "We couldn't find that upload. Choose the file again."
UPLOAD_GONE = "The uploaded file is no longer there. Choose the file again."
IMAGE_MAX_BYTES = 5 * 1024 * 1024
KEEP_UPLOADS = timedelta(hours=24)
CLEAN_UP_EVERY_S = 3600

BULLETS = 5
BULLET_MAX = 160
TITLE_MAX = 150
NOTES_MAX = 4000


def upload_path_ok(path: str, user_id: str) -> bool:
    """Check 1: ``{user_id}/{file}.pptx|.ppt`` exactly, so a request can never reach
    another user's files or the user's own committed originals."""
    parts = path.split("/")
    return (
        len(parts) == 2
        and parts[0] == user_id
        and parts[1] not in ("", ".", "..")
        and "\\" not in path
        and extension(parts[1]) is not None
    )


async def _remove_quietly(store, bucket: str, paths: list[str]) -> None:
    try:
        await store.remove_files(bucket, paths)
    except SupabaseUnavailable as exc:
        logger.error("Could not delete %d file(s) from %s: %s", len(paths), bucket, exc)


# -- Analyze --------------------------------------------------------------------

def _check_and_extract(data: bytes) -> tuple[list[dict[str, Any]], int]:
    prs = check_pptx(data)
    slides = extract(prs)
    return slides, len(slides)


async def _convert_ppt(converter: SlideConverter, data: bytes) -> bytes:
    with tempfile.TemporaryDirectory(prefix="intellispeak-ppt-") as tmp:
        src = Path(tmp) / "upload.ppt"
        src.write_bytes(data)
        try:
            out = await converter.ppt_to_pptx(src, Path(tmp) / "out")
        except ConversionError as exc:
            logger.info("A .ppt upload could not be converted: %s", exc.reason)
            raise ImportRejected("conversion_failed") from exc
        return out.read_bytes()


async def _reject(store, *, user_id: str, path: str, name: str, size: int, code: str) -> None:
    """Every failure after check 1: the import is recorded as rejected and the file deleted."""
    try:
        await store.insert_import({
            "user_id": user_id, "storage_path": path, "original_name": name[:255], "size_bytes": size,
            "status": "rejected", "error_code": code,
        })
    except SupabaseUnavailable as exc:
        logger.error("Could not record a rejected import: %s", exc)
    await _remove_quietly(store, UPLOADS_BUCKET, [path])


async def analyze(store, converter: SlideConverter, *, user_id: str, storage_path: str,
                  original_name: str) -> dict[str, Any]:
    """POST /imports/analyze: the checks of spec 6.7 in order, then extraction."""
    if not upload_path_ok(storage_path, user_id):
        raise AppError(404, "not_found", UPLOAD_MISSING)
    try:
        data = await store.download_file(UPLOADS_BUCKET, storage_path)
    except FileMissing as exc:
        raise AppError(404, "not_found", UPLOAD_MISSING) from exc
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc

    size = len(data)
    converted = False
    try:
        if size > MAX_BYTES:
            raise ImportRejected("file_too_large")
        if sniff(data, original_name) == "ole":
            if not converter.available():
                raise ImportRejected("legacy_ppt")
            data = await _convert_ppt(converter, data)
            converted = True
            if len(data) > MAX_BYTES:
                raise ImportRejected("file_too_large")
        slides, count = await run_in_threadpool(_check_and_extract, data)
    except ImportRejected as exc:
        logger.info("Import rejected: %s", exc.code)
        await _reject(store, user_id=user_id, path=storage_path, name=original_name, size=size, code=exc.code)
        raise AppError(REJECTION_STATUS[exc.code], exc.code, extra=exc.extra) from exc

    path = storage_path
    try:
        if converted:
            # Keep the converted .pptx: commit, export and slide images all read it.
            path = storage_path.rsplit(".", 1)[0] + ".pptx"
            await store.upload_file(UPLOADS_BUCKET, path, data, PPTX_MIME)
            await _remove_quietly(store, UPLOADS_BUCKET, [storage_path])
        row = await store.insert_import({
            "user_id": user_id, "storage_path": path, "original_name": original_name[:255], "size_bytes": size,
            "status": "analyzed", "extracted": slides, "slide_count": count,
            "notes_count": sum(1 for s in slides if s["notes"]),
        })
    except SupabaseUnavailable as exc:
        logger.error("Could not save an analyzed import: %s", exc)
        raise AppError(503, "service_unavailable") from exc

    logger.info("Import analyzed: import=%s slides=%d converted=%s", row["id"], count, converted)
    return {
        "import_id": str(row["id"]), "slide_count": count, "notes_count": row["notes_count"],
        "converted": converted, "preview": preview(slides),
    }


# -- Commit ---------------------------------------------------------------------

def slides_payload(extracted: list[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    """One slide per extracted slide: bullets are the first 5 blocks, each cut to 160 characters.
    The import keeps every block; only the slide row's bullets are capped."""
    return [
        {
            "position": int(s["position"]),
            "title": cut(s.get("title") or "", TITLE_MAX),
            "bullets": [cut(block, BULLET_MAX) for block in slide_blocks(s)][:BULLETS],
            "notes": (s.get("notes") or "")[:NOTES_MAX],
        }
        for s in extracted
    ]


def commit_status(mode: str, slides: list[dict[str, Any]]) -> str:
    if mode == "ai":
        return "generating"
    if mode == "notes" and any(s["notes"].strip() for s in slides):
        return "ready"
    return "needs_script"


async def commit(store, converter: SlideConverter, gateway: LLMGateway, settings: Settings,
                 background: BackgroundTasks, *, user_id: str, import_id: str, title: str, script_mode: str,
                 duration_min: int | None, now: datetime | None = None) -> dict[str, Any]:
    """POST /imports/{id}/commit (FR2.5.4)."""
    now = now or datetime.now(timezone.utc)
    try:
        row = await store.get_import(import_id, user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if row is None:
        raise AppError(404, "not_found", UPLOAD_MISSING)
    if row["status"] != "analyzed" or not row.get("extracted"):
        raise AppError(409, "invalid_state")

    slides = slides_payload(row["extracted"], script_mode)
    presentation_id = str(uuid4())
    original = f"{user_id}/{presentation_id}/original.pptx"
    render_status = "pending" if converter.available() else "unavailable"

    # Copy first, then commit, then delete the upload: a failure at any step
    # leaves either the analyzed import or the finished deck, never a deck
    # without its file.
    try:
        await store.copy_file(UPLOADS_BUCKET, row["storage_path"], original)
    except FileMissing as exc:
        raise AppError(409, "invalid_state", UPLOAD_GONE) from exc
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc

    try:
        usage_id = await store.commit_import(
            import_id, user_id, presentation_id=presentation_id, title=title, mode=script_mode,
            duration_min=duration_min, original_path=original, render_status=render_status, slides=slides,
            user_limit=quota.bucket_limit(settings, "generation"), project_limit=settings.project_daily_requests,
            window_start=quota.window_start(now),
        )
    except QuotaExceeded as exc:
        await _remove_quietly(store, UPLOADS_BUCKET, [original])
        raise quota.quota_error(exc, "generation", now) from exc
    except JobRefused as exc:
        await _remove_quietly(store, UPLOADS_BUCKET, [original])
        if exc.code == "not_found":
            raise AppError(404, "not_found", UPLOAD_MISSING) from exc
        raise AppError(409, exc.code) from exc
    except SupabaseUnavailable as exc:
        await _remove_quietly(store, UPLOADS_BUCKET, [original])
        logger.error("Could not commit import %s: %s", import_id, exc)
        raise AppError(503, "service_unavailable") from exc

    await _remove_quietly(store, UPLOADS_BUCKET, [row["storage_path"]])
    background.add_task(
        after_commit, store, converter, gateway, settings, user_id=user_id, presentation_id=presentation_id,
        usage_id=usage_id if script_mode == "ai" else None, render=render_status == "pending",
    )
    status = commit_status(script_mode, slides)
    logger.info("Import committed: import=%s presentation=%s mode=%s", import_id, presentation_id, script_mode)
    return {"presentation_id": presentation_id, "status": status, "render_status": render_status}


async def after_commit(store, converter: SlideConverter, gateway: LLMGateway, settings: Settings, *,
                       user_id: str, presentation_id: str, usage_id: int | None, render: bool) -> None:
    """The script job and slide rendering run side by side, so images don't wait for the AI."""
    work = []
    if usage_id is not None:
        work.append(script_job.run_script_job(
            store, gateway, settings, user_id=user_id, presentation_id=presentation_id, usage_id=usage_id
        ))
    if render:
        work.append(render_images(store, converter, user_id=user_id, presentation_id=presentation_id))
    await asyncio.gather(*work)


# -- Replace and clean-up ---------------------------------------------------------

async def discard(store, *, user_id: str, import_id: str) -> None:
    """DELETE /imports/{id} (FR2.5.5): deletes the upload. Already discarded is fine."""
    try:
        row = await store.get_import(import_id, user_id)
        if row is None:
            raise AppError(404, "not_found", UPLOAD_MISSING)
        if row["status"] == "committed":
            raise AppError(409, "invalid_state")
        if row["status"] == "abandoned":
            return
        await store.remove_files(UPLOADS_BUCKET, [row["storage_path"]])
        await store.abandon_imports([str(row["id"])])
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc


async def clean_up_imports(store, now: datetime | None = None) -> int:
    """Uploads still analyzed or rejected after 24 hours: files deleted, rows abandoned."""
    now = now or datetime.now(timezone.utc)
    rows = await store.stale_imports(now - KEEP_UPLOADS)
    if not rows:
        return 0
    await store.remove_files(UPLOADS_BUCKET, [r["storage_path"] for r in rows])
    await store.abandon_imports([str(r["id"]) for r in rows])
    logger.info("Cleaned up %d old upload(s)", len(rows))
    return len(rows)


async def housekeeping_forever(store, every_s: float = CLEAN_UP_EVERY_S) -> None:
    """At startup: renders cut short by a restart become failed (Retry); then the
    upload clean-up runs now and every hour."""
    try:
        failed = await store.fail_unfinished_renders()
        if failed:
            logger.warning("Marked %d unfinished slide render(s) as failed", failed)
    except Exception as exc:  # noqa: BLE001 - startup must go on
        logger.error("Could not check for unfinished slide renders: %s", exc)
    while True:
        try:
            await clean_up_imports(store)
        except Exception as exc:  # noqa: BLE001 - keep cleaning
            logger.error("Upload clean-up failed: %s", exc)
        await asyncio.sleep(every_s)


# -- Slide images (FR2.5.7) ------------------------------------------------------------

def _hidden(data: bytes) -> list[bool]:
    return hidden_flags(open_deck(data))


async def render_images(store, converter: SlideConverter, *, user_id: str, presentation_id: str) -> None:
    """pending -> rendering -> done, or failed. Never raises."""
    try:
        if not await store.set_render_status(presentation_id, "rendering", current=("pending",)):
            return
    except SupabaseUnavailable as exc:
        logger.error("Could not start rendering %s: %s", presentation_id, exc)
        return

    uploaded: list[str] = []
    try:
        deck = await store.get_presentation(presentation_id, user_id)
        if deck is None or not deck.get("original_path"):
            raise FileMissing(presentation_id)
        data = await store.download_file(UPLOADS_BUCKET, deck["original_path"])
        hidden = await run_in_threadpool(_hidden, data)
        visible = [i for i, h in enumerate(hidden, start=1) if not h]
        images = []
        with tempfile.TemporaryDirectory(prefix="intellispeak-render-") as tmp:
            src = Path(tmp) / "deck.pptx"
            src.write_bytes(data)
            pngs = await converter.render_slides(src, Path(tmp) / "out")
            if len(pngs) != len(visible):
                raise ConversionError(f"{len(pngs)} pages for {len(visible)} visible slides")
            for position, png in zip(visible, pngs):
                image = png.read_bytes()
                if len(image) > IMAGE_MAX_BYTES:
                    raise ConversionError(f"slide {position} image is over 5 MB")
                path = f"{user_id}/{presentation_id}/{position}.png"
                await store.upload_file(IMAGES_BUCKET, path, image, "image/png")
                uploaded.append(path)
                images.append({"position": position, "path": path})
        if not await store.save_slide_images(presentation_id, user_id, images):
            # Deleted, or superseded, while rendering: don't leave the images behind.
            await _remove_quietly(store, IMAGES_BUCKET, uploaded)
            return
        logger.info("Rendered %d slide image(s) for %s", len(images), presentation_id)
    except Exception as exc:  # noqa: BLE001 - any failure leaves text previews and Retry
        reason = exc.reason if isinstance(exc, ConversionError) else type(exc).__name__
        logger.warning("Slide images for %s failed: %s", presentation_id, reason)
        await _remove_quietly(store, IMAGES_BUCKET, uploaded)
        try:
            await store.set_render_status(presentation_id, "failed", current=("rendering",))
        except SupabaseUnavailable as err:
            logger.error("Could not mark rendering of %s failed: %s", presentation_id, err)


async def retry_images(store, converter: SlideConverter, background: BackgroundTasks, *, user_id: str,
                       presentation_id: str) -> dict[str, str]:
    """POST /presentations/{id}/images/retry: only when rendering failed."""
    deck = await get_owned_presentation(store, presentation_id, user_id)
    if deck.get("source") != "import" or deck.get("render_status") != "failed":
        raise AppError(409, "invalid_state")
    if not converter.available():
        raise AppError(409, "invalid_state", "Slide images need LibreOffice on the server.")
    try:
        if not await store.set_render_status(presentation_id, "pending", current=("failed",)):
            raise AppError(409, "invalid_state")
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    background.add_task(render_images, store, converter, user_id=user_id, presentation_id=presentation_id)
    return {"render_status": "pending"}
