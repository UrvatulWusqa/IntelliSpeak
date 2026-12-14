"""Outline generation and regeneration (spec 6.2).

A new outline checks the brief first (FR2.2.1): the rule checks of
``brief_rules`` before any quota or Gemini call (422 with the rule's code), then
the AI's own check inside the outline request. The AI writes the outline (status
ok), or gives a verdict: invalid (no meaning), needs_clarification (meaningful
but vague) or rejected (harmful). A verdict is a normal answer, returned as 200
``{status, reason, suggestions}``; only suggestions that share a word with the
topic are kept. A refused brief uses no generation and counts toward the day's
invalid briefs (FR2.8.5); once they are used up, no new outline is made that
day, even from a clear brief (429 ``invalid_brief_limit``). Regenerating an outline doesn't check again: its brief
was accepted already.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import model_validator

from app.api.errors import MESSAGES, AppError
from app.core.config import Settings
from app.schemas.content import BriefVerdict, OutlineCheckOut, OutlineOut, OutlineRequest, OutlineSlide
from app.services.content import brief_rules, quota, timing
from app.services.llm import prompts
from app.services.llm.gemini_gateway import LLMGateway
from app.services.supabase_gateway import StateConflict, SupabaseUnavailable

logger = logging.getLogger(__name__)

# spec 7.2
OUTLINE_CALL = {"temperature": 0.7, "max_output_tokens": 2048, "timeout_s": 30}

# Added when Gemini returns one slide too few (spec 6.2, step 4).
CLOSING_SLIDE = OutlineSlide(title="Questions and close", points="Thank the audience and invite questions")

REGENERATE_FROM = ("outline", "failed")

# The verdict for meaningless text (FR2.2.1); the AI's own wording is not shown.
INVALID_TOPIC_REASON = "We couldn't understand this topic. Please describe what your presentation is about."


def outline_schema(slide_count: int) -> type[OutlineOut]:
    """OutlineOut that also rejects a slide count more than 1 away from the target.

    The gateway's corrective retry then quotes this error back to Gemini, so a
    badly sized outline gets one more try before ``ai_bad_output``.
    """

    class Outline(OutlineOut):
        @model_validator(mode="after")
        def _close_to_target(self):
            if abs(len(self.slides) - slide_count) > 1:
                raise ValueError(f"expected exactly {slide_count} slides, got {len(self.slides)}")
            return self

    return Outline


def outline_check_schema(slide_count: int, *, ask_for_clarity: bool = True) -> type[OutlineCheckOut]:
    """OutlineCheckOut whose fields must agree with its status. A mismatch gets the
    gateway's corrective retry, like a badly sized outline."""

    class Outline(OutlineCheckOut):
        @model_validator(mode="after")
        def _consistent(self):
            if self.status == "ok":
                if len(self.slides) < 3 or abs(len(self.slides) - slide_count) > 1:
                    raise ValueError(f"expected exactly {slide_count} slides, got {len(self.slides)}")
            elif self.status == "needs_clarification":
                if not ask_for_clarity:
                    raise ValueError('status must be "ok", "invalid" or "rejected"')
                if not self.reason:
                    raise ValueError("needs_clarification needs a reason")
            elif self.status == "rejected" and not self.reason:
                raise ValueError("rejected needs a reason")
            return self

    return Outline


def brief_error(problems: list[brief_rules.RuleError]) -> AppError:
    """The 422 for a brief that fails the rule checks: the first problem's code, and all of them."""
    first = problems[0]
    return AppError(422, first.code, extra={
        "field": first.field,
        "errors": [{"field": p.field, "code": p.code, "message": MESSAGES.get(p.code, "")} for p in problems],
    })


def verdict(topic: str, reply: OutlineCheckOut) -> BriefVerdict:
    """What the page shows for a brief the AI stopped. Only needs_clarification has
    suggestions, and only those that keep the topic's subject."""
    if reply.status == "invalid":
        return BriefVerdict(status="invalid", reason=INVALID_TOPIC_REASON)
    if reply.status == "rejected":
        return BriefVerdict(status="rejected", reason=reply.reason)
    related = brief_rules.related_suggestions(topic, list(reply.suggestions))[:3]
    if len(related) < len(reply.suggestions):
        logger.info("Dropped %d unrelated suggestion(s)", len(reply.suggestions) - len(related))
    return BriefVerdict(status="needs_clarification", reason=reply.reason, suggestions=related)


async def _stopped_by_ai(store, settings: Settings, user_id: str, topic: str,
                         reply: OutlineCheckOut) -> quota.Uncounted:
    """The refund for a brief the AI stopped: with its verdict once it is counted as an
    invalid brief, or with the day's limit error instead."""
    try:
        await quota.record_invalid_brief(store, settings, user_id=user_id)
    except AppError as exc:
        return quota.Uncounted(error=exc)
    logger.info("Brief stopped by the AI: %s", reply.status)
    return quota.Uncounted(result=verdict(topic, reply))


def fit_slide_count(slides: list[OutlineSlide], slide_count: int) -> list[OutlineSlide]:
    """One slide off is allowed: trim the one before the close, or add a closing slide."""
    slides = list(slides)
    if len(slides) > slide_count:
        del slides[-2]
    elif len(slides) < slide_count:
        slides.append(CLOSING_SLIDE)
    return slides


def slides_payload(slides: list[OutlineSlide]) -> list[dict[str, str]]:
    return [{"title": s.title, "points": s.points} for s in slides]


def slides_out(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"id": r["id"], "position": r["position"], "title": r["title"], "points": (r.get("bullets") or [""])[0]}
        for r in rows
    ]


async def _profile(store, user_id: str, use_profile: bool) -> prompts.SpeakerProfile | None:
    if not use_profile:
        return None
    try:
        row = await store.get_prompt_profile(user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if not row:
        return None
    return prompts.SpeakerProfile(
        skill_level=row.get("skill_level") or "beginner",
        categories=tuple(row.get("presentation_goals") or ()),
    )


async def get_owned_presentation(store, presentation_id: str, user_id: str) -> dict[str, Any]:
    """The user's presentation, or 404 ``not_found`` (also for someone else's, spec 9)."""
    try:
        row = await store.get_presentation(presentation_id, user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if row is None:
        raise AppError(404, "not_found")
    return row


async def _call(store, gateway: LLMGateway, settings: Settings, *, user_id: str, brief: prompts.Brief,
                profile: prompts.SpeakerProfile | None, save):
    slide_count = timing.slide_count(brief.duration_min)
    system, contents = prompts.outline_prompt(brief, profile, slide_count)

    async def fit_and_save(result):
        return await save(fit_slide_count(result.parsed.slides, slide_count))

    return await quota.run_ai(
        store, gateway, settings, user_id=user_id, kind="outline", save=fit_and_save,
        model=settings.gemini_model_main, system=system, contents=contents,
        schema=outline_schema(slide_count), **OUTLINE_CALL,
    )


async def _read_slides(store, presentation_id: str) -> list[dict[str, Any]]:
    try:
        return slides_out(await store.outline_slides(presentation_id))
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc


async def create_outline(store, gateway: LLMGateway, settings: Settings, *, user_id: str,
                         request: OutlineRequest) -> dict[str, Any] | BriefVerdict:
    """POST /presentations/outline: a new presentation in status outline, with its slides,
    or the AI's verdict on a brief it stopped."""
    # After the day's invalid briefs, no new outline at all (FR2.8.5): checked first.
    await quota.check_invalid_briefs(store, settings, user_id=user_id)
    problems = brief_rules.check_brief(request.topic, request.audience, request.audience_other)
    if problems:
        # Counted before any quota or Gemini call. At the day's limit the limit error replaces the rule's.
        await quota.record_invalid_brief(store, settings, user_id=user_id)
        logger.info("Brief refused by the rules: %s", problems[0].code)
        raise brief_error(problems)

    brief = prompts.Brief(
        topic=request.topic, audience=request.audience_label, duration_min=request.duration_min,
        goal=request.goal, tone=request.tone, notes=request.notes,
    )
    profile = await _profile(store, user_id, request.use_profile)
    stored_brief = {
        "topic": request.topic, "audience": request.audience_label, "notes": request.notes,
        "duration_min": request.duration_min, "goal": request.goal, "tone": request.tone, "theme": request.theme,
    }

    slide_count = timing.slide_count(brief.duration_min)
    ask = not request.skip_ai_check
    system, contents = prompts.outline_check_prompt(brief, profile, slide_count, ask_for_clarity=ask)

    async def save(result) -> str:
        reply = result.parsed
        if reply.status != "ok":
            raise await _stopped_by_ai(store, settings, user_id, request.topic, reply)
        slides = fit_slide_count(reply.slides, slide_count)
        try:
            return await store.create_ai_presentation(user_id, stored_brief, slides_payload(slides))
        except SupabaseUnavailable as exc:
            logger.error("Could not save a new outline: %s", exc)
            raise AppError(503, "service_unavailable") from exc

    presentation_id = await quota.run_ai(
        store, gateway, settings, user_id=user_id, kind="outline", save=save,
        model=settings.gemini_model_main, system=system, contents=contents,
        schema=outline_check_schema(slide_count, ask_for_clarity=ask), **OUTLINE_CALL,
    )
    if isinstance(presentation_id, BriefVerdict):
        return presentation_id
    logger.info("Outline created: presentation=%s", presentation_id)
    return {"presentation_id": presentation_id, "slides": await _read_slides(store, presentation_id)}


async def regenerate_outline(store, gateway: LLMGateway, settings: Settings, *, user_id: str,
                             presentation_id: str) -> dict[str, Any]:
    """POST /presentations/{id}/outline/regenerate: a new outline from the same brief."""
    row = await get_owned_presentation(store, presentation_id, user_id)
    # Checked before any quota is used; replace_outline checks again atomically.
    if row["source"] != "ai" or row["status"] not in REGENERATE_FROM:
        raise AppError(409, "invalid_state")

    brief = prompts.Brief(
        topic=row["topic"], audience=row["audience"], duration_min=row["duration_min"],
        goal=row["goal"], tone=row["tone"], notes=row.get("notes") or "",
    )
    profile = await _profile(store, user_id, True)

    async def save(slides: list[OutlineSlide]) -> None:
        try:
            await store.replace_outline(presentation_id, user_id, slides_payload(slides))
        except StateConflict as exc:
            raise AppError(409, "invalid_state") from exc
        except SupabaseUnavailable as exc:
            logger.error("Could not save a new outline for %s: %s", presentation_id, exc)
            raise AppError(503, "service_unavailable") from exc

    await _call(store, gateway, settings, user_id=user_id, brief=brief, profile=profile, save=save)
    logger.info("Outline regenerated: presentation=%s", presentation_id)
    return {"presentation_id": presentation_id, "slides": await _read_slides(store, presentation_id)}

