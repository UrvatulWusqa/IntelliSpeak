"""Module 2 request, response and Gemini output models.

The Gemini output models (spec 7.4) are sent to Gemini as the response schema
and used again to validate what comes back, so a reply that ignores the schema
is caught before anything is saved.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationInfo, field_validator

# ---------------------------------------------------------------------------
# GET /api/content/usage
# ---------------------------------------------------------------------------


class UsageBucket(BaseModel):
    used: int
    limit: int
    resets_at: datetime


class UsageOut(BaseModel):
    generation: UsageBucket
    refine: UsageBucket


def _text(max_length: int, min_length: int = 0):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length)]


# ---------------------------------------------------------------------------
# Outline (spec 5.1, 5.2, 6.2)
# ---------------------------------------------------------------------------

# The fixed audiences (agreed with the team), plus "other" with the user's own words.
AUDIENCES = {
    "classmates": "Classmates",
    "teachers": "Teachers or examiners",
    "panel": "Evaluation panel",
    "investors": "Investors or judges",
    "public": "General public",
}
AudienceKey = Literal["classmates", "teachers", "panel", "investors", "public", "other"]
Goal = Literal["inform", "persuade", "teach", "pitch"]
Tone = Literal["conversational", "formal", "inspiring"]
Theme = Literal["indigo", "ocean", "sunrise", "graphite"]


class OutlineRequest(BaseModel):
    # Defaults are validated too, so a missing audience_other is caught when audience is "other".
    model_config = ConfigDict(validate_default=True)

    topic: _text(200, 5)
    audience: AudienceKey
    # Required when audience is "other", e.g. "hospital staff" or "Grade 9 students".
    audience_other: _text(100) | None = None
    duration_min: int = Field(ge=2, le=30)
    goal: Goal
    tone: Tone = "conversational"
    theme: Theme = "indigo"
    notes: _text(1000) = ""
    use_profile: bool = True

    @field_validator("audience_other")
    @classmethod
    def _other_needs_words(cls, value: str | None, info: ValidationInfo) -> str | None:
        if info.data.get("audience") != "other":
            return None
        if not value or len(value) < 2:
            raise ValueError("Describe your audience in a few words.")
        return value

    @property
    def audience_label(self) -> str:
        """What is stored in presentations.audience: the fixed label, or the user's own words."""
        return self.audience_other if self.audience == "other" else AUDIENCES[self.audience]


class OutlineSlideOut(BaseModel):
    id: str
    position: int
    title: str
    points: str


class OutlineResponse(BaseModel):
    presentation_id: str
    slides: list[OutlineSlideOut]


# ---------------------------------------------------------------------------
# Gemini output schemas (spec 7.4)
# ---------------------------------------------------------------------------


class OutlineSlide(BaseModel):
    title: _text(150, 3)
    points: _text(160)


class OutlineOut(BaseModel):
    slides: Annotated[list[OutlineSlide], Field(min_length=3, max_length=25)]


Layout = Literal["title", "section", "points", "two_column", "statement", "closing"]


class Column(BaseModel):
    heading: _text(30)
    items: Annotated[list[_text(70)], Field(min_length=1, max_length=3)]


class LayoutData(BaseModel):
    subtitle: _text(80) | None = None
    left: Column | None = None
    right: Column | None = None
    quote: _text(120) | None = None
    label: _text(40) | None = None
    cta: _text(60) | None = None
    sign_off: _text(40) | None = None


class ScriptSlide(BaseModel):
    position: int
    layout: Layout
    layout_data: LayoutData
    bullets: Annotated[list[_text(90)], Field(min_length=1, max_length=5)]
    script: _text(4000, 20)
    talking_points: Annotated[list[_text(60)], Field(min_length=3, max_length=5)]


class ScriptOut(BaseModel):
    slides: list[ScriptSlide]


class ImportScriptSlide(BaseModel):
    """Imported slides keep their own design, so there is no layout here (spec 7.4)."""

    position: int
    script: _text(4000, 20)
    talking_points: Annotated[list[_text(60)], Field(min_length=3, max_length=5)]


class ImportScriptOut(BaseModel):
    slides: list[ImportScriptSlide]


class Proposal(BaseModel):
    field: Literal["title", "bullets", "script"]
    before: str
    after: str


class RefineOut(BaseModel):
    reply: _text(600, 1)
    proposal: Proposal | None


class PointsOut(BaseModel):
    talking_points: Annotated[list[_text(60)], Field(min_length=3, max_length=5)]


class JobStarted(BaseModel):
    status: Literal["generating"]


class RestoreResponse(BaseModel):
    slide: dict
    revision_id: str


# ---------------------------------------------------------------------------
# AI chat refinement and points (spec 5.1, 5.2, 6.4, 6.6)
# ---------------------------------------------------------------------------


class Selection(BaseModel):
    """Selected script text. Offsets count UTF-16 code units, as the browser's
    textarea does; the server converts them before comparing."""
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=4000)

    @field_validator("end")
    @classmethod
    def end_after_start(cls, end: int, info: ValidationInfo) -> int:
        start = info.data.get("start")
        if start is not None and end <= start:
            raise ValueError("The selection must end after it starts.")
        return end


class RefineRequest(BaseModel):
    message: _text(500, 1)
    selection: Selection | None = None


class RefineResponse(BaseModel):
    user_message: dict
    assistant_message: dict


class PointsResponse(BaseModel):
    talking_points: list[str]
    points_stale: bool
    revision_id: str


# -- PPTX import (spec 5.1, 6.7) ------------------------------------------------

class AnalyzeRequest(BaseModel):
    storage_path: _text(400, 3)
    original_name: _text(255, 1)


class CoachingExercise(BaseModel):
    id: str
    title: str
    instructions: str
    category: str
    completed: bool


class FocusAreaOut(BaseModel):
    key: str
    name: str
    rank: int
    exercises: list[CoachingExercise]
    more_available: bool = False      # unassigned catalogue exercises left at the user's level


class CoachingOut(BaseModel):
    source: Literal["profile", "analysis"]
    focus_areas: list[FocusAreaOut]


class ImportPreviewSlide(BaseModel):
    position: int
    title: str
    kicker: str = ""
    blocks: list[str] = []      # the grouped text, up to 8 blocks of 140 characters
    more_blocks: int = 0        # blocks found beyond those 8


class AnalyzeResponse(BaseModel):
    import_id: str
    slide_count: int
    notes_count: int
    converted: bool = False   # an old .ppt converted with LibreOffice
    preview: list[ImportPreviewSlide]


ScriptMode = Literal["ai", "notes", "none"]


class CommitRequest(BaseModel):
    model_config = ConfigDict(validate_default=True)

    title: _text(200, 1)
    script_mode: ScriptMode
    # The talk length the AI writes to (2 to 30 minutes); only with script_mode ai.
    duration_min: int | None = Field(default=None, ge=2, le=30)

    @field_validator("duration_min")
    @classmethod
    def only_for_ai(cls, value: int | None, info: ValidationInfo) -> int | None:
        if info.data.get("script_mode") != "ai":
            return None
        if value is None:
            raise ValueError("Choose how long the talk should be.")
        return value


class CommitResponse(BaseModel):
    presentation_id: str
    status: str
    render_status: str


class RenderStarted(BaseModel):
    render_status: Literal["pending"]
