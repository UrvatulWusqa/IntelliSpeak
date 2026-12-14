"""Errors in the Module 1 shape: ``{"detail": <message>, "code": <code>}``.

Routes raise ``AppError`` instead of building responses by hand. Extra fields
(for example ``resets_at`` on quota errors) are added next to ``detail`` and
``code``. The frontend maps ``code`` to its own wording (``lib/errorMessages.js``),
so ``detail`` is a sensible fallback rather than the final text.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# Spec 5.3, plus service_unavailable for when the backend can't reach Supabase.
MESSAGES: dict[str, str] = {
    "validation_error": "Some fields need fixing.",
    "not_found": "We couldn't find that presentation.",
    "ai_quota_exceeded": "You've used today's AI allowance. It resets at midnight Pacific time.",
    "ai_busy": "AI is busy today. Try again after the daily reset.",
    "ai_unavailable": "The AI didn't respond. Try again in a minute.",
    "ai_bad_output": "The AI gave an unusable answer. Try again.",
    "content_blocked": "The AI couldn't help with this topic. Try rewording it.",
    "job_in_progress": "The script is already being written.",
    "invalid_state": "This can't be done right now.",
    "proposal_stale": "This part of the script has changed. Ask again.",
    "service_unavailable": "IntelliSpeak can't reach its database right now. Try again in a minute.",
    # PPTX import (spec 5.3, 6.7)
    "file_too_large": "This file is over 25 MB.",
    "file_type_invalid": "Choose a .pptx file.",
    "legacy_ppt": "Old .ppt files aren't supported. In PowerPoint, choose File > Save As > .pptx.",
    "file_encrypted": "Remove the password in PowerPoint (File > Info > Protect Presentation) and upload again.",
    "file_corrupt": "This file seems damaged. Open and save it again in PowerPoint.",
    "too_many_slides": "This deck has too many slides; the limit is 60.",
    "no_text_found": "We couldn't find any text in this deck.",
    "conversion_failed": "We couldn't convert this .ppt file. Save it as .pptx in PowerPoint and try again.",
    # Brief checks before a new outline (FR2.2.1, FR2.8.5)
    "topic_required": "Enter a topic.",
    "topic_too_short": "Enter a topic of at least 5 characters.",
    "topic_needs_words": "Describe your topic in at least 2 words.",
    "topic_gibberish": "This doesn't look like a topic yet. Describe what your talk is about in a few words.",
    "topic_repeats": "Remove the repeated letters from your topic.",
    "topic_unrecognised": "Use at least one everyday word that says what your talk is about.",
    "audience_other_required": "Describe your audience in a few words.",
    "audience_other_length": "Describe your audience in 3 to 100 characters.",
    "audience_other_invalid": "Describe your audience in real words, for example hospital staff.",
    "invalid_brief_limit": "You've sent 5 briefs that couldn't be used today, so new outlines are paused until tomorrow.",
    # Coaching (spec 6.9)
    "no_more_exercises": "You've done every exercise for this area at your level. Nice work.",
    # Module 4 recordings (Module 4 spec 5.3). not_found and file_too_large get
    # recording wording from app/services/recordings.py.
    "consent_required": "Please confirm you agree to the recording being stored for analysis.",
    "too_long": "Recordings can be up to 10 minutes. Trim the video and try again.",
    "too_short": "Recordings need to be at least 2 minutes long, so there's enough speech to analyse.",
    "upload_missing": "The upload didn't finish. Please try again.",
    "audio_invalid": "We couldn't read the audio from this video.",
    "video_invalid": "We couldn't use this video file. Try an MP4, MOV or WebM video.",
    "analysis_busy": "Analysis is paused until the monthly allowance resets.",
    "storage_unavailable": "Uploads are unavailable right now. Try again in a minute.",
    "recording_deleted": "This recording was deleted after 14 days. Your scores and report are kept.",
}

# Paths whose request-validation errors use the {detail, code} shape. Module 1
# routes keep FastAPI's default 422 body, which the sign-in page already handles.
VALIDATION_PREFIXES = ("/api/content", "/api/recordings")


class AppError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        detail: str | None = None,
        *,
        extra: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail or MESSAGES.get(code, "Something went wrong.")
        self.extra = extra or {}
        self.headers = headers

    def to_response(self) -> JSONResponse:
        body = {"detail": self.detail, "code": self.code, **self.extra}
        return JSONResponse(jsonable_encoder(body), status_code=self.status, headers=self.headers)


def _field_errors(exc: RequestValidationError) -> list[dict[str, str]]:
    errors = []
    for err in exc.errors():
        loc = [str(part) for part in err.get("loc", ()) if part not in ("body", "query", "path")]
        message = str(err.get("msg", "Invalid value")).removeprefix("Value error, ")
        errors.append({"field": ".".join(loc), "message": message})
    return errors


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return exc.to_response()

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        if not request.url.path.startswith(VALIDATION_PREFIXES):
            return await request_validation_exception_handler(request, exc)
        return JSONResponse(
            {"detail": MESSAGES["validation_error"], "code": "validation_error", "errors": _field_errors(exc)},
            status_code=422,
        )
