"""Module 4 recording API models (spec 5.1)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

VideoMime = Literal["video/mp4", "video/quicktime", "video/webm"]


class RecordingCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    presentation_id: UUID | None = None
    # Under 2 or over 10 minutes are the friendlier too_short and too_long errors, not validation errors.
    duration_s: float = Field(gt=0, le=36_000)
    # False is consent_required (spec 5.3), so it isn't checked here.
    consent: bool
    video_mime: VideoMime
    # True: the browser converted the video to 720p H.264 MP4 (spec 6.2).
    compressed: bool

    @model_validator(mode="after")
    def _compressed_is_mp4(self) -> RecordingCreate:
        if self.compressed and self.video_mime != "video/mp4":
            raise ValueError("a compressed video is always video/mp4")
        return self


class UploadLink(BaseModel):
    url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]
    expires_at: datetime


class PlaybackLink(BaseModel):
    url: str
    expires_at: datetime
    kind: Literal["video", "audio"]


class AnalysisUsage(BaseModel):
    """This month's analyses; ``limit`` and ``resets_at`` are null for the local runner (no cap)."""
    runner: Literal["modal", "local"]
    used: int
    limit: int | None
    resets_at: datetime | None


class RecordingCreated(BaseModel):
    session_id: UUID
    audio_upload: UploadLink
    video_upload: UploadLink


class AudioQueued(BaseModel):
    analysis_status: Literal["queued"] = "queued"
