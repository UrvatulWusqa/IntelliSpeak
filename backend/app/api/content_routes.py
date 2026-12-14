"""Module 2 content API (spec 5.1). Every route needs a signed-in user."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Response, status
from fastapi.responses import JSONResponse

from app.api import auth_routes
from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import Settings, get_settings
from app.schemas.content import (
    AnalyzeRequest, AnalyzeResponse, BriefVerdict, CoachingOut, CommitRequest, CommitResponse, FocusAreaOut, JobStarted, OutlineRequest, OutlineResponse,
    PointsResponse, RefineRequest, RefineResponse, RenderStarted, RestoreResponse, UsageOut,
)
from app.services.content import coaching, editor, importer, outline, quota, refine, script_job
from app.services.content.converter import SlideConverter, get_converter
from app.services.content.pptx_export import PPTX_MIME
from app.services.content.quota import QuotaStore
from app.services.llm.gemini_gateway import LLMGateway, get_llm_gateway

router = APIRouter(prefix="/api/content", tags=["content"])


def get_content_store() -> QuotaStore:
    """The backend's Supabase client. It reuses the sign-in gateway's single HTTP client."""
    return auth_routes.get_gateway()  # type: ignore[return-value]


@router.get("/usage", response_model=UsageOut)
async def usage(
    user: AuthenticatedUser = Depends(get_current_user),
    store: QuotaStore = Depends(get_content_store),
    settings: Settings = Depends(get_settings),
):
    """Today's AI use for the signed-in user (FR2.8.4). ``resets_at`` is midnight Pacific time, in UTC."""
    return await quota.get_usage(store, settings, user_id=user.id)


@router.post("/presentations/outline", response_model=OutlineResponse, status_code=status.HTTP_201_CREATED,
             responses={200: {"model": BriefVerdict, "description": "The AI's check stopped the brief (FR2.2.1)"}})
async def create_outline(
    body: OutlineRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
    gateway: LLMGateway = Depends(get_llm_gateway),
    settings: Settings = Depends(get_settings),
):
    """Creates a presentation in status outline from the brief (FR2.2.1, FR2.2.2). Uses 1 generation.

    When the AI's check stops the brief, answers 200 with its verdict instead
    (``BriefVerdict``: status, reason, suggestions) and uses no generation."""
    created = await outline.create_outline(store, gateway, settings, user_id=user.id, request=body)
    if isinstance(created, BriefVerdict):
        return JSONResponse(created.model_dump(), status_code=status.HTTP_200_OK)
    return created


@router.post("/presentations/{presentation_id}/outline/regenerate", response_model=OutlineResponse)
async def regenerate_outline(
    presentation_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
    gateway: LLMGateway = Depends(get_llm_gateway),
    settings: Settings = Depends(get_settings),
):
    """"Try a different outline" (FR2.2.5): replaces every slide. Only in status outline or failed."""
    return await outline.regenerate_outline(store, gateway, settings, user_id=user.id, presentation_id=str(presentation_id))


@router.post("/presentations/{presentation_id}/script", response_model=JobStarted,
             status_code=status.HTTP_202_ACCEPTED)
async def write_script(
    presentation_id: UUID,
    background: BackgroundTasks,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
    gateway: LLMGateway = Depends(get_llm_gateway),
    settings: Settings = Depends(get_settings),
):
    """Starts the script job (FR2.2.6). Uses 1 generation, refunded if the job fails.

    Progress arrives through Realtime on the presentation row; a notification
    follows on success or failure. 409 ``job_in_progress`` if it is already running.
    """
    return await script_job.start_script(
        store, gateway, settings, user_id=user.id, presentation_id=str(presentation_id), background=background
    )


@router.get("/presentations/{presentation_id}/export.pptx", response_class=Response,
            responses={200: {"content": {PPTX_MIME: {}}}})
async def export_pptx(
    presentation_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
):
    """Downloads the deck (FR2.3.7): themed slides for AI decks, the original file
    with scripts in the notes for imports."""
    data, name = await editor.export_pptx(store, user_id=user.id, presentation_id=str(presentation_id))
    return Response(content=data, media_type=PPTX_MIME, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/slides/{slide_id}/refine", response_model=RefineResponse)
async def refine_slide(
    slide_id: UUID,
    body: RefineRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
    gateway: LLMGateway = Depends(get_llm_gateway),
    settings: Settings = Depends(get_settings),
):
    """Sends a chat message about the slide (FR2.4.3, FR2.4.4). Uses 1 refine message.

    Both messages are saved before the reply is sent. With a ``selection``, the
    AI only changes that part of the script.
    """
    return await refine.send_message(store, gateway, settings, user_id=user.id, slide_id=str(slide_id), request=body)


@router.post("/refine/{message_id}/apply", response_model=RestoreResponse)
async def apply_proposal(
    message_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
):
    """Applies the reply's proposed change and saves a revision (FR2.4.5). 409
    ``proposal_stale`` if the text changed since the proposal."""
    return await refine.apply_proposal(store, user_id=user.id, message_id=str(message_id))


@router.post("/refine/{message_id}/discard", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def discard_proposal(
    message_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
):
    """Marks the reply's proposed change as discarded (FR2.4.5)."""
    await refine.discard_proposal(store, user_id=user.id, message_id=str(message_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/slides/{slide_id}/points/refresh", response_model=PointsResponse)
async def refresh_points(
    slide_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
    gateway: LLMGateway = Depends(get_llm_gateway),
    settings: Settings = Depends(get_settings),
):
    """Rewrites the teleprompter points from the script (FR2.3.4). Uses 1 refine
    message; the previous points are kept in the slide's history."""
    return await refine.refresh_points(store, gateway, settings, user_id=user.id, slide_id=str(slide_id))


@router.post("/slides/{slide_id}/revisions/{revision_id}/restore", response_model=RestoreResponse)
async def restore_revision(
    slide_id: UUID,
    revision_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
):
    """Restores a version of the slide (FR2.3.6). The current state is saved as a
    new version first, so the restore can be undone."""
    return await editor.restore_revision(store, user_id=user.id, slide_id=str(slide_id), revision_id=str(revision_id))


@router.delete("/presentations/{presentation_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_presentation(
    presentation_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
):
    """Deletes the presentation, its slides, history and chat, and any stored files."""
    await editor.delete_presentation(store, user_id=user.id, presentation_id=str(presentation_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- PPTX import (spec 6.7) ----------------------------------------------------------

@router.post("/imports/analyze", response_model=AnalyzeResponse)
async def analyze_import(
    body: AnalyzeRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
    converter: SlideConverter = Depends(get_converter),
):
    """Checks an uploaded deck and extracts its text (FR2.5.2, FR2.5.3).

    The browser uploads the file to ``presentation-uploads/{user_id}/{uuid}.pptx``
    first. A rejected file is deleted and the reply carries the reason's code.
    An old .ppt is converted when LibreOffice is installed.
    """
    return await importer.analyze(
        store, converter, user_id=user.id, storage_path=body.storage_path, original_name=body.original_name
    )


@router.post("/imports/{import_id}/commit", response_model=CommitResponse, status_code=status.HTTP_201_CREATED)
async def commit_import(
    import_id: UUID,
    body: CommitRequest,
    background: BackgroundTasks,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
    converter: SlideConverter = Depends(get_converter),
    gateway: LLMGateway = Depends(get_llm_gateway),
    settings: Settings = Depends(get_settings),
):
    """Creates the presentation from an analyzed upload (FR2.5.4). ``ai`` uses 1
    generation and starts the script job; slide images are made in the background."""
    return await importer.commit(
        store, converter, gateway, settings, background, user_id=user.id, import_id=str(import_id),
        title=body.title, script_mode=body.script_mode, duration_min=body.duration_min,
    )


@router.delete("/imports/{import_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def discard_import(
    import_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
):
    """Replace (FR2.5.5): deletes the uploaded file."""
    await importer.discard(store, user_id=user.id, import_id=str(import_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/presentations/{presentation_id}/images/retry", response_model=RenderStarted,
             status_code=status.HTTP_202_ACCEPTED)
async def retry_images(
    presentation_id: UUID,
    background: BackgroundTasks,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
    converter: SlideConverter = Depends(get_converter),
):
    """Makes the slide images again after a failure (FR2.5.7)."""
    return await importer.retry_images(
        store, converter, background, user_id=user.id, presentation_id=str(presentation_id)
    )


@router.get("/coaching", response_model=CoachingOut)
async def get_coaching(
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
):
    """Focus areas and their exercises (FR2.6.1, FR2.6.2, FR2.6.6). Re-ranks only when the
    profile or the latest analysed session changed since the last visit."""
    return await coaching.get_coaching(store, user_id=user.id)


@router.post("/coaching/{area}/more", response_model=FocusAreaOut)
async def more_exercises(
    area: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store=Depends(get_content_store),
):
    """"Get 3 more" (FR2.6.5): only once every exercise in the area is done."""
    return await coaching.assign_more(store, user_id=user.id, area=area)
