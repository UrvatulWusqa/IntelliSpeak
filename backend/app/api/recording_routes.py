"""Module 4 recording API (spec 5.1). Every route needs a signed-in user.

Results are read by the browser straight from Supabase under RLS; these routes
handle what involves R2, job creation or server-owned session fields.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from app.api import auth_routes
from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import Settings, get_settings
from app.schemas.recordings import AnalysisUsage, AudioQueued, PlaybackLink, RecordingCreate, RecordingCreated, UploadLink
from app.services import recordings
from app.services.analysis_dispatch import Dispatcher, get_dispatcher
from app.services.r2 import RecordingStorage, get_storage
from app.services.recordings import RecordingStore

router = APIRouter(prefix="/api/recordings", tags=["recordings"])


usage_router = APIRouter(prefix="/api/analysis", tags=["recordings"])


def get_recording_store() -> RecordingStore:
    """The backend's Supabase client, shared with the sign-in and content routes."""
    return auth_routes.get_gateway()  # type: ignore[return-value]


@router.post("", response_model=RecordingCreated, status_code=status.HTTP_201_CREATED)
async def create_recording(
    body: RecordingCreate,
    user: AuthenticatedUser = Depends(get_current_user),
    store: RecordingStore = Depends(get_recording_store),
    storage: RecordingStorage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
):
    """Creates the upload session and returns presigned PUT links for the audio and the video (FR4.1.5, FR4.1.7).

    The links are valid for 15 minutes and locked to one key and content type.
    """
    return await recordings.create(store, storage, settings, user_id=user.id, request=body)


@router.post("/{session_id}/audio-complete", response_model=AudioQueued, status_code=status.HTTP_202_ACCEPTED)
async def audio_complete(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store: RecordingStore = Depends(get_recording_store),
    storage: RecordingStorage = Depends(get_storage),
    dispatcher: Dispatcher = Depends(get_dispatcher),
    settings: Settings = Depends(get_settings),
):
    """Checks the uploaded WAV, queues the speech analysis and starts it (FR4.1.7, spec 5.2)."""
    return await recordings.audio_complete(store, storage, dispatcher, settings, user_id=user.id,
                                           session_id=str(session_id))


@router.post("/{session_id}/video-link", response_model=UploadLink)
async def video_link(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store: RecordingStore = Depends(get_recording_store),
    storage: RecordingStorage = Depends(get_storage),
):
    """A new presigned PUT for the video, while the recording waits for it (compression outlasted the first link)."""
    return await recordings.video_link(store, storage, user_id=user.id, session_id=str(session_id))


@router.post("/{session_id}/video-complete", status_code=status.HTTP_200_OK, response_class=Response)
async def video_complete(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store: RecordingStore = Depends(get_recording_store),
    storage: RecordingStorage = Depends(get_storage),
):
    """Checks the uploaded video and marks the recording's media ready (spec 5.2)."""
    await recordings.video_complete(store, storage, user_id=user.id, session_id=str(session_id))
    return Response(status_code=status.HTTP_200_OK)


@router.get("/{session_id}/playback", response_model=PlaybackLink)
async def playback(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store: RecordingStore = Depends(get_recording_store),
    storage: RecordingStorage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
):
    """A one-hour viewing link for the report's player (FR4.6.5): the video, or the audio if the video
    never arrived. 410 recording_deleted after retention (FR4.7.2)."""
    return await recordings.playback(store, storage, settings, user_id=user.id, session_id=str(session_id))


@router.post("/{session_id}/retry", response_model=AudioQueued, status_code=status.HTTP_202_ACCEPTED)
async def retry(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store: RecordingStore = Depends(get_recording_store),
    dispatcher: Dispatcher = Depends(get_dispatcher),
    settings: Settings = Depends(get_settings),
):
    """Analyses a failed or partial recording again, while its audio is still stored (spec 8.3)."""
    return await recordings.retry(store, dispatcher, settings, user_id=user.id, session_id=str(session_id))


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_recording(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    store: RecordingStore = Depends(get_recording_store),
    storage: RecordingStorage = Depends(get_storage),
):
    """Cancel or delete (FR4.1.9): removes both R2 objects, then the session with its runs and results."""
    await recordings.delete(store, storage, user_id=user.id, session_id=str(session_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@usage_router.get("/usage", response_model=AnalysisUsage)
async def analysis_usage(
    user: AuthenticatedUser = Depends(get_current_user),
    store: RecordingStore = Depends(get_recording_store),
    settings: Settings = Depends(get_settings),
):
    """This month's analyses against the Modal allowance, for the Upload page (spec 5.1, 6.1)."""
    return await recordings.usage(store, settings)
