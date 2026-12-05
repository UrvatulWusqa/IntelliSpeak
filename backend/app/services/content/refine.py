"""AI chat refinement and teleprompter points refresh (spec 6.4, 6.6, FR2.4).

Sending a message: load the slide and its neighbours, check the selection,
reserve 1 refine message, call Gemini with ``RefineOut``, check the proposal
against the current text (one corrective call if it doesn't match), then save
both messages together. A proposal that still doesn't match is dropped and the
reply says so.

Apply and the points refresh run in database functions, so the revision, the
new text and the message state change in one transaction.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.api.errors import AppError
from app.core.config import Settings
from app.schemas.content import PointsOut, Proposal, RefineOut, RefineRequest, Selection
from app.services.content import quota
from app.services.content.outline import get_owned_presentation
from app.services.content.script_job import Spent, cut
from app.services.llm import prompts
from app.services.llm.gemini_gateway import AIError, LLMGateway
from app.services.supabase_gateway import JobRefused, SupabaseUnavailable

logger = logging.getLogger(__name__)

REFINE_CALL = {"temperature": 0.4, "max_output_tokens": 2048, "timeout_s": 30}
POINTS_CALL = {"temperature": 0.3, "max_output_tokens": 512, "timeout_s": 20}
HISTORY = 10
NO_MATCH = "I couldn't match that to your current text."
TITLE_MAX, BULLET_MAX, BULLETS_MAX, SCRIPT_MAX, POINT_MAX = 150, 90, 5, 4000, 60
STALE_SELECTION = "The selected text has changed. Select it again."


# -- Text matching ----------------------------------------------------------------

def unique_span(text: str, needle: str) -> tuple[int, int] | None:
    """(start, end) of ``needle`` in ``text`` if it occurs exactly once (overlaps
    count as more than once). Mirrors public.unique_position() in SQL."""
    if not needle:
        return None
    first = text.find(needle)
    if first < 0 or first != text.rfind(needle):
        return None
    return first, first + len(needle)


def loose_match(text: str, needle: str) -> str | None:
    """The exact passage of ``text`` that matches ``needle`` up to whitespace, if
    there is exactly one. Gemini sometimes turns a line break into a space."""
    words = needle.split()
    if not words:
        return None
    pattern = r"\s+".join(re.escape(w) for w in words)
    found = [m.group(0) for m in re.finditer(pattern, text)]
    return found[0] if len(found) == 1 else None


def utf16_index(text: str, offset: int) -> int | None:
    """The Python index for a UTF-16 offset (what the browser counts), or None
    if it falls past the end or inside a character outside the BMP."""
    units = 0
    for i, ch in enumerate(text):
        if units == offset:
            return i
        units += 2 if ord(ch) > 0xFFFF else 1
        if units > offset:
            return None
    return len(text) if units == offset else None


def resolve_selection(script: str, selection: Selection | None) -> tuple[int, int] | None:
    """The selection as Python indices; 409 ``proposal_stale`` if the script no longer has it there."""
    if selection is None:
        return None
    start, end = utf16_index(script, selection.start), utf16_index(script, selection.end)
    if start is None or end is None or script[start:end] != selection.text:
        raise AppError(409, "proposal_stale", STALE_SELECTION)
    return start, end


def _bullet_lines(text: str) -> list[str]:
    return [line.strip() for line in text.split("\n") if line.strip()]


SCRIPT_ONLY = "This slide comes from the speaker's own file: only its script can change."


def fit_proposal(proposal: Proposal, slide: dict[str, Any], span: tuple[int, int] | None, *,
                 script_only: bool = False) -> tuple[dict | None, str | None]:
    """Checks a proposal against the slide (spec 6.4, step 6). Returns the
    proposal to save (normalised) or the reason it can't be used. Imported
    slides (``script_only``) keep the title and bullets of the file."""
    field, before, after = proposal.field, proposal.before, proposal.after
    if script_only and field != "script":
        return None, SCRIPT_ONLY
    if span is not None and field != "script":
        return None, "With a selection, only change the script inside it."
    if field == "title":
        if before.strip() != (slide.get("title") or "").strip():
            return None, "For a title change, before must be the whole current title."
        before, after = slide.get("title") or "", after.strip()
        if not after or "\n" in after or len(after) > TITLE_MAX:
            return None, f"The new title must be one line under {TITLE_MAX} characters."
    elif field == "bullets":
        current = slide.get("bullets") or []
        if _bullet_lines(before) != [b.strip() for b in current]:
            return None, "For bullets, before must be the whole current list, one bullet per line."
        lines = _bullet_lines(after)
        if not 1 <= len(lines) <= BULLETS_MAX or any(len(line) > BULLET_MAX for line in lines):
            return None, f"The new bullets must be 1 to {BULLETS_MAX} lines, each under {BULLET_MAX} characters."
        before, after = "\n".join(current), "\n".join(lines)
    else:
        script = slide.get("script") or ""
        found = unique_span(script, before)
        if found is None:
            exact = loose_match(script, before)
            found = unique_span(script, exact) if exact else None
            if found is None:
                return None, "before must be copied exactly from the script and appear only once in it."
            before = exact
        if span is not None and not (span[0] <= found[0] and found[1] <= span[1]):
            return None, "Change only text inside the selected passage."
        if len(script) - len(before) + len(after) > SCRIPT_MAX:
            return None, f"The script must stay under {SCRIPT_MAX} characters."
    if before == after:
        return None, "The change must differ from the current text."
    return {"field": field, "before": before, "after": after}, None


def _current(slide: dict[str, Any], field: str) -> str:
    if field == "bullets":
        return "\n".join(slide.get("bullets") or [])
    return slide.get(field) or ""


# -- Loading ------------------------------------------------------------------------

async def _owned_slide(store, slide_id: str, user_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The user's slide and its presentation, or 404; 409 while the script job writes."""
    try:
        slide = await store.get_slide(slide_id, user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if slide is None:
        raise AppError(404, "not_found", "We couldn't find that slide.")
    deck = await get_owned_presentation(store, slide["presentation_id"], user_id)
    if deck["status"] == "generating":
        raise AppError(409, "job_in_progress")
    return slide, deck


# -- Sending a message -----------------------------------------------------------------

async def send_message(store, gateway: LLMGateway, settings: Settings, *, user_id: str, slide_id: str,
                       request: RefineRequest, now: datetime | None = None) -> dict[str, Any]:
    """POST /slides/{id}/refine (spec 6.4). Uses 1 refine message, refunded on failure."""
    sent_at = now or datetime.now(timezone.utc)
    slide, deck = await _owned_slide(store, slide_id, user_id)
    span = resolve_selection(slide.get("script") or "", request.selection)
    try:
        titles = await store.slide_titles(deck["id"])
        history = await store.refine_history(slide_id, user_id, HISTORY)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc

    index = next((i for i, s in enumerate(titles) if s["id"] == slide_id), 0)
    system, contents = prompts.refine_prompt(
        deck, slide, index + 1, len(titles),
        titles[index - 1]["title"] if index > 0 else None,
        titles[index + 1]["title"] if index + 1 < len(titles) else None,
        (slide.get("script") or "")[span[0]:span[1]] if span else None,
        history, request.message,
    )
    call = {"kind": "refine", "model": settings.gemini_model_chat, "system": system, "schema": RefineOut, **REFINE_CALL}

    usage_id = await quota.reserve(store, settings, user_id=user_id, kind="refine", now=now)
    spent = Spent(model=settings.gemini_model_chat)
    try:
        result = await gateway.generate_json(contents=contents, **call)
        spent.add(result)
        reply, proposal = await _checked_reply(gateway, call, contents, result.parsed, slide, span, spent,
                                               script_only=deck.get("source") == "import")
        user_msg = {"content": request.message,
                    "selection": request.selection.model_dump() if request.selection else None}
        rows = await store.save_refine_exchange(
            slide_id, user_id, user_msg, {"content": reply, "proposal": proposal}, sent_at
        )
    except AIError as exc:
        spent.requests += exc.requests
        await _refund(store, usage_id, spent, exc.usage_status)
        raise quota.ai_error(exc, now) from exc
    except JobRefused as exc:  # the slide was deleted meanwhile
        await _refund(store, usage_id, spent, "error")
        raise AppError(404, "not_found", "We couldn't find that slide.") from exc
    except SupabaseUnavailable as exc:
        await _refund(store, usage_id, spent, "error")
        raise AppError(503, "service_unavailable") from exc
    except Exception:
        await _refund(store, usage_id, spent, "error")
        raise

    await quota.settle(store, usage_id, status="ok", counted=True, model=spent.model, input_tokens=spent.input_tokens,
                       output_tokens=spent.output_tokens, latency_ms=spent.latency_ms,
                       gemini_requests=max(1, spent.requests))
    logger.info("Refine reply: slide=%s proposal=%s requests=%d", slide_id, proposal["field"] if proposal else None,
                spent.requests)
    return {"user_message": rows[0], "assistant_message": rows[1]}


async def _checked_reply(gateway: LLMGateway, call: dict, contents: list[str], out: RefineOut,
                         slide: dict[str, Any], span: tuple[int, int] | None, spent: Spent, *,
                         script_only: bool = False) -> tuple[str, dict | None]:
    """Step 6: the reply and a usable proposal (or None), with at most one corrective call."""
    if out.proposal is None:
        return out.reply, None
    proposal, reason = fit_proposal(out.proposal, slide, span, script_only=script_only)
    if proposal is not None:
        return out.reply, proposal

    field = "script" if span is not None or script_only else out.proposal.field
    fix = prompts.refine_fix_message(reason, field, _current(slide, field))
    try:
        retry = await gateway.generate_json(contents=[*contents, fix], **call)
    except AIError as exc:
        # The first reply is still worth showing; only its proposal is lost.
        spent.requests += exc.requests
        return f"{out.reply} {NO_MATCH}", None
    spent.add(retry)
    if retry.parsed.proposal is None:
        return retry.parsed.reply, None  # it chose to ask instead
    proposal, _ = fit_proposal(retry.parsed.proposal, slide, span, script_only=script_only)
    if proposal is not None:
        return retry.parsed.reply, proposal
    return f"{out.reply} {NO_MATCH}", None


async def _refund(store, usage_id: int, spent: Spent, status: str) -> None:
    await quota.settle(store, usage_id, status=status, counted=False, model=spent.model,
                       input_tokens=spent.input_tokens, output_tokens=spent.output_tokens,
                       latency_ms=spent.latency_ms, gemini_requests=spent.requests)


# -- Apply and discard ------------------------------------------------------------------

async def apply_proposal(store, *, user_id: str, message_id: str) -> dict[str, Any]:
    """POST /refine/{id}/apply (spec 6.4). 409 ``proposal_stale`` if the text changed."""
    try:
        outcome = await store.apply_refine_proposal(message_id, user_id)
        result = outcome.get("result")
        if result == "not_found":
            raise AppError(404, "not_found", "We couldn't find that change.")
        if result == "stale":
            raise AppError(409, "proposal_stale")
        if result != "applied":
            raise AppError(409, "invalid_state", "This change was already applied or closed.")
        slide = await store.get_slide(outcome["slide_id"], user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    logger.info("Applied refine proposal %s", message_id)
    return {"slide": slide, "revision_id": str(outcome["revision_id"])}


async def discard_proposal(store, *, user_id: str, message_id: str) -> None:
    """POST /refine/{id}/discard: 404 if missing, 409 if not pending."""
    try:
        if await store.discard_proposal(message_id, user_id):
            return
        message = await store.get_refine_message(message_id, user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    if message is None or message.get("proposal") is None:
        raise AppError(404, "not_found", "We couldn't find that change.")
    raise AppError(409, "invalid_state", "This change was already applied or closed.")


# -- Points refresh ------------------------------------------------------------------

async def refresh_points(store, gateway: LLMGateway, settings: Settings, *, user_id: str, slide_id: str,
                         now: datetime | None = None) -> dict[str, Any]:
    """POST /slides/{id}/points/refresh (spec 6.6). Uses 1 refine message; the old
    points are kept as a revision."""
    slide, _deck = await _owned_slide(store, slide_id, user_id)
    script = slide.get("script") or ""
    if not script.strip():
        raise AppError(409, "invalid_state", "Write a script for this slide first.")
    system, contents = prompts.points_prompt(script)

    async def save(result) -> str:
        points = [cut(p, POINT_MAX) for p in result.parsed.talking_points if p.strip()]
        if len(points) < 3:
            raise AppError(502, "ai_bad_output")
        try:
            return await store.save_points(slide_id, user_id, points, script)
        except JobRefused as exc:
            raise AppError(404 if exc.code == "not_found" else 409, exc.code) from exc
        except SupabaseUnavailable as exc:
            raise AppError(503, "service_unavailable") from exc

    revision_id = await quota.run_ai(
        store, gateway, settings, user_id=user_id, kind="points", now=now, save=save,
        model=settings.gemini_model_chat, system=system, contents=contents, schema=PointsOut, **POINTS_CALL,
    )
    try:
        fresh = await store.get_slide(slide_id, user_id)
    except SupabaseUnavailable as exc:
        raise AppError(503, "service_unavailable") from exc
    return {"talking_points": fresh["talking_points"], "points_stale": fresh["points_stale"], "revision_id": revision_id}
