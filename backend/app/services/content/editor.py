"""Editor actions that need the backend (spec 5.1): export, restore a revision,
and delete a presentation. Hand edits go straight to Supabase under RLS."""

from __future__ import annotations

import logging
from typing import Any

from fastapi.concurrency import run_in_threadpool

from app.api.errors import AppError
from app.services.content.outline import get_owned_presentation
from app.services.content.pptx_export import build_ai_deck, build_import_deck, filename
from app.services.supabase_gateway import FileMissing, JobRefused, SupabaseUnavailable

logger = logging.getLogger(__name__)

UPLOADS_BUCKET = "presentation-uploads"
IMAGES_BUCKET = "slide-images"


async def export_pptx(store, *, user_id: str, presentation_id: str) -> tuple[bytes, str]:
    """GET /presentations/{id}/export.pptx: (file bytes, download filename)."""
    deck = await get_owned_presentation(store, presentation_id, user_id)
    if deck["status"] == "generating":
        raise AppError(409, "job_in_progress")
    try:
        slides = await store.export_slides(presentation_id)
        if deck.get("source") == "import":
            if not deck.get("original_path"):
                raise AppError(409, "invalid_state", "The original file of this presentation is missing.")
            original = await store.download_file(UPLOADS_BUCKET, deck["original_path"])
            data = await run_in_threadpool(build_import_deck, original, slides)
        else:
            data = await run_in_threadpool(build_ai_deck, deck, slides)
    except FileMissing as exc:
        logger.error("Original upload missing for %s", presentation_id)
        raise AppError(409, "invalid_state", "The original file of this presentation is missing.") from exc
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    logger.info("Exported presentation=%s slides=%d", presentation_id, len(slides))
    return data, filename(deck.get("title") or "")


async def restore_revision(store, *, user_id: str, slide_id: str, revision_id: str) -> dict[str, Any]:
    """POST /slides/{id}/revisions/{revision_id}/restore (FR2.3.6)."""
    try:
        new_revision = await store.restore_slide_revision(slide_id, revision_id, user_id)
        slide = await store.get_slide(slide_id, user_id)
    except JobRefused as exc:
        if exc.code == "not_found":
            raise AppError(404, "not_found", "We couldn't find that version.") from exc
        raise AppError(409, exc.code) from exc
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    return {"slide": slide, "revision_id": new_revision}


async def delete_presentation(store, *, user_id: str, presentation_id: str) -> None:
    """DELETE /presentations/{id}: stored files first, then the row (cascade).

    If the files can't be removed the row stays, so the user can try again and
    nothing is left behind unreachable.
    """
    deck = await get_owned_presentation(store, presentation_id, user_id)
    try:
        slides = await store.export_slides(presentation_id)
        images = [s["image_path"] for s in slides if s.get("image_path")]
        if deck.get("original_path"):
            await store.remove_files(UPLOADS_BUCKET, [deck["original_path"]])
        await store.remove_files(IMAGES_BUCKET, images)
        await store.delete_presentation(presentation_id, user_id)
    except SupabaseUnavailable as exc:
        logger.error("Could not delete presentation %s: %s", presentation_id, exc)
        raise AppError(503, "service_unavailable") from exc
    logger.info("Deleted presentation=%s", presentation_id)
