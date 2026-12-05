"""The script job (spec 6.3, FR2.2.6 to FR2.2.8).

``POST /presentations/{id}/script`` locks the presentation and reserves 1
generation in one database call, answers 202, and runs ``run_script_job`` in
the background. The job writes progress to the presentation row (Realtime
shows it in the browser), calls Gemini once for every slide, checks the total
length (one corrective call at most), fixes up layouts and over-long text, then
saves everything in one transaction and sends a notification.

A failure we or Gemini caused never uses up the generation. A job lost on a
server restart is caught by ``sweep_stuck_jobs``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import BackgroundTasks
from pydantic import BaseModel, Field, StringConstraints, ValidationError, field_validator, model_validator

from app.api.errors import MESSAGES, AppError
from app.core.config import Settings
from app.schemas.content import ImportScriptSlide, Layout, ScriptSlide
from app.services.content import import_inputs, quota, timing
from app.services.content.editor import IMAGES_BUCKET
from app.services.content.outline import _profile, get_owned_presentation
from app.services.llm import prompts
from app.services.llm.gemini_gateway import AIError, GenResult, LLMGateway
from app.services.supabase_gateway import (
    FileMissing, JobRefused, QuotaExceeded, SlidesChanged, StateConflict, SupabaseUnavailable,
)

logger = logging.getLogger(__name__)

# spec 7.2. The thinking cap keeps the model's hidden reasoning from crowding out
# a 30-minute script, which needs about 10,000 output tokens.
SCRIPT_CALL = {"temperature": 0.7, "max_output_tokens": 16384, "timeout_s": 90, "thinking_budget": 1024}
IMPORT_SCRIPT_CALL = {"temperature": 0.5, "max_output_tokens": 16384, "timeout_s": 90, "thinking_budget": 1024}
FIX_CALL = {"temperature": 0.5, "max_output_tokens": 8192, "timeout_s": 60, "thinking_budget": 512}

# Gemini's part of a job stops here, well inside the 5 minutes after which the
# sweep calls a job stuck. The length fix is skipped if it can't fit.
WRITE_DEADLINE_S = 240
FIX_LATEST_START_S = 150
STUCK_AFTER_MIN = 5
SWEEP_EVERY_S = 60

LENGTH_TOLERANCE = 0.15   # whole deck, spec 6.1
SLIDE_TOLERANCE = 0.10    # one slide, spec 7.3

DEFAULT_SIGN_OFF = "Thank you · Questions?"

# job_label when a job fails (spec 6.3: the user message), next to MESSAGES.
JOB_MESSAGES = {
    **MESSAGES,
    "slides_changed": "The outline changed while the script was being written. Try again.",
    "interrupted": "Writing the script was interrupted. Try again.",
    "internal_error": "Something went wrong on our side. Try again.",
}

LABEL_WRITING = "Writing scripts and talking points"
LABEL_READING = "Reading your slides"

# An import's script waits this long for its slide images (spec 6.3 step 4), then goes as text only.
IMAGE_WAIT_S = 60
IMAGE_POLL_S = 3
RENDERING = ("pending", "rendering")


# -- What Gemini returns ------------------------------------------------------
# Looser than ScriptSlide on purpose: text over its limit is cut to fit after the
# reply (spec 6.13), so only missing parts cost a corrective retry. The strict
# ScriptSlide still checks the result before it is saved.

def _clean(items: list[str]) -> list[str]:
    return [" ".join(i.split()) for i in items if i and i.strip()]


class _Column(BaseModel):
    heading: str = ""
    items: list[str] = []


class _LayoutData(BaseModel):
    subtitle: str | None = None
    left: _Column | None = None
    right: _Column | None = None
    quote: str | None = None
    label: str | None = None
    cta: str | None = None
    sign_off: str | None = None


_Script = Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=4000)]


def _three_or_more(value: list[str]) -> list[str]:
    value = _clean(value)
    if len(value) < 3:
        raise ValueError("each slide needs 3 to 5 talking points")
    return value


# Field order matters: Gemini writes the JSON in schema order, so the talking
# points come after the script they follow.
class GenSlide(BaseModel):
    position: int
    layout: Layout
    layout_data: _LayoutData | None = None
    bullets: list[str]
    script: _Script
    talking_points: list[str]

    @field_validator("bullets")
    @classmethod
    def _one_or_more(cls, value: list[str]) -> list[str]:
        value = _clean(value)
        if not value:
            raise ValueError("each slide needs at least 1 bullet")
        return value

    @field_validator("talking_points")
    @classmethod
    def _points(cls, value: list[str]) -> list[str]:
        return _three_or_more(value)


class GenScript(BaseModel):
    slides: list[GenSlide]


class FixSlide(BaseModel):
    position: int
    script: _Script
    talking_points: list[str]

    @field_validator("talking_points")
    @classmethod
    def _points(cls, value: list[str]) -> list[str]:
        return _three_or_more(value)


class FixScript(BaseModel):
    slides: list[FixSlide]


class GenImportScript(BaseModel):
    slides: list[FixSlide]


def import_schema(slide_count: int) -> type[GenImportScript]:
    """Imports: a script and points per slide; titles and bullets stay the original's."""
    class ImportScript(GenImportScript):
        @model_validator(mode="after")
        def _one_per_slide(self):
            if len(self.slides) != slide_count:
                raise ValueError(f"expected exactly {slide_count} slides, got {len(self.slides)}")
            return self

    return ImportScript


def script_schema(slide_count: int) -> type[GenScript]:
    class Script(GenScript):
        @model_validator(mode="after")
        def _one_per_slide(self):
            if len(self.slides) != slide_count:
                raise ValueError(f"expected exactly {slide_count} slides, got {len(self.slides)}")
            return self

    return Script


def fix_schema(positions: list[int]) -> type[FixScript]:
    wanted = sorted(positions)

    class Fix(FixScript):
        @model_validator(mode="after")
        def _only_those(self):
            got = sorted(s.position for s in self.slides)
            if got != wanted:
                raise ValueError(f"expected slides {wanted}, got {got}")
            return self

    return Fix


# -- Fitting the reply --------------------------------------------------------

def cut(text: str | None, limit: int) -> str:
    """Shortens to ``limit`` characters at a word boundary, ending with an ellipsis."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    room = text[: limit - 1]
    if " " in room:
        room = room.rsplit(" ", 1)[0]
    return room.rstrip(" ,;:.-–—") + "…"


def in_order(slides: list) -> list:
    """Matched by position when the positions are 1..n; otherwise the reply's order."""
    if sorted(s.position for s in slides) == list(range(1, len(slides) + 1)):
        return sorted(slides, key=lambda s: s.position)
    return list(slides)


def _column(col: _Column) -> dict[str, Any]:
    return {"heading": cut(col.heading, 30), "items": [cut(i, 70) for i in _clean(col.items)][:3]}


def _has_columns(data: _LayoutData | None) -> bool:
    return bool(data and data.left and data.right and _clean(data.left.items) and _clean(data.right.items))


def fit_slides(slides: list[GenSlide], *, audience: str, duration_min: int) -> list[dict[str, Any]]:
    """Layout rules and limits of spec 6.13: first slide title, last closing, at most
    3 sections (only in decks of 10 or more) and 1 statement per 5 slides; every
    text cut to its limit; missing layout fields filled from the bullets."""
    n = len(slides)
    sections_left = 3 if n >= 10 else 0
    statements_left = n // 5
    fitted = []
    for i, s in enumerate(slides):
        bullets = [cut(b, 90) for b in s.bullets][:5]
        data = s.layout_data or _LayoutData()
        layout = s.layout
        if i == 0:
            layout = "title"
        elif i == n - 1:
            layout = "closing"
        elif layout in ("title", "closing"):
            layout = "points"
        elif layout == "section":
            if sections_left:
                sections_left -= 1
            else:
                layout = "points"
        elif layout == "statement":
            if statements_left:
                statements_left -= 1
            else:
                layout = "points"
        elif layout == "two_column" and not _has_columns(data):
            layout = "points"

        if layout == "title":
            layout_data = {"subtitle": cut(data.subtitle or f"{audience} · {duration_min} min", 80)}
        elif layout == "closing":
            layout_data = {"cta": cut(data.cta or bullets[-1], 60), "sign_off": cut(data.sign_off or DEFAULT_SIGN_OFF, 40)}
        elif layout == "statement":
            layout_data = {"quote": cut(data.quote or bullets[0], 120)}
            if data.label and data.label.strip():
                layout_data["label"] = cut(data.label, 40)
        elif layout == "two_column":
            layout_data = {"left": _column(data.left), "right": _column(data.right)}
        else:
            layout_data = {}

        fitted.append({
            "position": i + 1,
            "layout": layout,
            "layout_data": layout_data,
            "bullets": bullets,
            "script": s.script,
            "talking_points": [cut(p, 60) for p in s.talking_points][:5],
        })
    return fitted


def fit_import(slides: list[FixSlide], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Imports keep each slide's own title and bullets; only script and points come from the reply."""
    return [
        {"position": i + 1, "bullets": list(row.get("bullets") or []), "script": s.script,
         "talking_points": [cut(p, 60) for p in s.talking_points][:5]}
        for i, (s, row) in enumerate(zip(slides, rows))
    ]


def off_budget(fitted: list[dict[str, Any]], budgets: list[int], target: int) -> list[int]:
    """Indexes of the slides to rewrite, or [] when the deck is within ±15% (spec 6.1)."""
    words = [timing.word_count(s["script"]) for s in fitted]
    if abs(sum(words) - target) <= LENGTH_TOLERANCE * target:
        return []
    return [i for i, (w, b) in enumerate(zip(words, budgets)) if abs(w - b) > SLIDE_TOLERANCE * b]


def total_words(fitted: list[dict[str, Any]]) -> int:
    return sum(timing.word_count(s["script"]) for s in fitted)


# -- The job ------------------------------------------------------------------

@dataclass
class Spent:
    """Gemini use across the job's calls, for the ai_usage row."""
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    model: str | None = None
    images: int | None = None    # slide images in the import script's last request

    def add(self, result: GenResult) -> None:
        self.requests += result.requests
        self.input_tokens += result.input_tokens
        self.output_tokens += result.output_tokens
        self.latency_ms += result.latency_ms
        self.model = result.model


@dataclass
class JobInput:
    deck: dict[str, Any]
    slides: list[dict[str, Any]]
    brief: prompts.Brief | None          # None for imports
    profile: prompts.SpeakerProfile | None
    budgets: list[int]
    target: int
    duration_min: int
    extracted: list[dict[str, Any]] | None = None   # imports: the analyzed text (title, kicker, blocks, notes)
    started: float = field(default_factory=time.monotonic)

    @property
    def imported(self) -> bool:
        return self.deck.get("source") == "import"

    def context(self) -> list[str]:
        """The prompt's first lines: the brief, or an import's title and length."""
        if self.brief is None:
            return prompts.import_context(self.deck.get("title") or "", self.duration_min, self.profile)
        return prompts._brief_lines(self.brief, self.profile)


async def start_script(store, gateway: LLMGateway, settings: Settings, *, user_id: str, presentation_id: str,
                       background: BackgroundTasks, now: datetime | None = None) -> dict[str, str]:
    """POST /presentations/{id}/script: steps 1 to 3 of spec 6.3."""
    deck = await get_owned_presentation(store, presentation_id, user_id)
    kind = "import_script" if deck.get("source") == "import" else "script"
    now = now or datetime.now(timezone.utc)
    try:
        usage_id = await store.start_script_job(
            presentation_id, user_id, kind=kind,
            user_limit=quota.bucket_limit(settings, "generation"),
            project_limit=settings.project_daily_requests,
            window_start=quota.window_start(now),
        )
    except QuotaExceeded as exc:
        raise quota.quota_error(exc, "generation", now) from exc
    except JobRefused as exc:
        raise AppError(404 if exc.code == "not_found" else 409, exc.code) from exc
    except SupabaseUnavailable as exc:
        logger.error("Could not start a script job: %s", exc)
        raise AppError(503, "service_unavailable") from exc

    background.add_task(
        run_script_job, store, gateway, settings, user_id=user_id, presentation_id=presentation_id, usage_id=usage_id
    )
    logger.info("Script job started: presentation=%s usage=%s", presentation_id, usage_id)
    return {"status": "generating"}


async def _load(store, settings: Settings, *, user_id: str, presentation_id: str) -> JobInput:
    deck = await store.get_presentation(presentation_id, user_id)
    if deck is None:
        raise StateConflict(presentation_id)  # deleted while queued
    profile = await _profile(store, user_id, True)
    if deck.get("source") == "import":
        slides = await store.import_slides(presentation_id)
        extracted = await store.import_extracted(presentation_id)
        duration = int(deck.get("duration_min") or timing.suggested_minutes(len(slides)))
        target = timing.target_words(duration, settings.speaking_wpm)
        return JobInput(deck=deck, slides=slides, brief=None, profile=profile, duration_min=duration,
                        budgets=timing.slide_budgets(target, len(slides)), target=target, extracted=extracted)
    slides = await store.outline_slides(presentation_id)
    duration = int(deck["duration_min"])
    brief = prompts.Brief(
        topic=deck["topic"], audience=deck["audience"], duration_min=duration,
        goal=deck.get("goal") or "inform", tone=deck.get("tone") or "conversational", notes=deck.get("notes") or "",
    )
    target = timing.target_words(duration, settings.speaking_wpm)
    return JobInput(
        deck=deck, slides=slides, brief=brief, profile=profile, duration_min=duration,
        budgets=timing.slide_budgets(target, len(slides)), target=target,
    )


async def _write(store, gateway: LLMGateway, settings: Settings, job: JobInput, spent: Spent) -> list[dict[str, Any]]:
    """Steps 5 to 7: the script call, then the length check and at most one fix."""
    n = len(job.slides)
    if job.imported:
        fitted = await _write_import(store, gateway, settings, job, spent)
    else:
        await store.update_job(job.deck["id"], 30, LABEL_WRITING)
        outline = [(s["title"], (s.get("bullets") or [""])[0]) for s in job.slides]
        system, contents = prompts.script_prompt(job.brief, job.profile, outline, job.budgets)
        result = await gateway.generate_json(
            kind="script", model=settings.gemini_model_main, system=system, contents=contents,
            schema=script_schema(n), **SCRIPT_CALL,
        )
        spent.add(result)
        fitted = fit_slides(in_order(result.parsed.slides), audience=job.brief.audience,
                            duration_min=job.brief.duration_min)

    await store.update_job(job.deck["id"], 80, f"Checking length against {job.duration_min} minutes")
    off = off_budget(fitted, job.budgets, job.target)
    if off and time.monotonic() - job.started < FIX_LATEST_START_S:
        fitted = await _fix_length(gateway, settings, job, fitted, off, spent)
    return fitted


async def _rendered_images(store, job: JobInput) -> dict[int, str]:
    """Slide image paths by position once rendering is done, waiting up to 60 seconds
    while it is still running; {} when there are none (failed, unavailable, too slow)."""
    deck = job.deck
    status = deck.get("render_status")
    waited = 0.0
    while status in RENDERING and waited < IMAGE_WAIT_S:
        await asyncio.sleep(IMAGE_POLL_S)
        waited += IMAGE_POLL_S
        fresh = await store.get_presentation(deck["id"], deck["user_id"])
        if fresh is None:
            raise StateConflict(deck["id"])
        status = fresh.get("render_status")
    if status != "done":
        if status in RENDERING:
            logger.info("Slide images for %s not ready after %ss; writing from text only", deck["id"], IMAGE_WAIT_S)
        return {}
    rows = await store.import_slides(deck["id"])
    return {int(r["position"]): r["image_path"] for r in rows if r.get("image_path")}


async def _load_images(store, positions: list[int], paths: dict[int, str]) -> list[tuple[int, bytes]]:
    """Downloads and shrinks the chosen images; one that can't be read is left out."""
    images = []
    for position in positions:
        try:
            data = await store.download_file(IMAGES_BUCKET, paths[position])
            images.append((position, await asyncio.to_thread(import_inputs.downscale, data)))
        except (FileMissing, SupabaseUnavailable, OSError, ValueError) as exc:
            logger.warning("Slide image %s could not be read (%s); sending its text only", position,
                           type(exc).__name__)
    return images


async def _write_import(store, gateway: LLMGateway, settings: Settings, job: JobInput,
                        spent: Spent) -> list[dict[str, Any]]:
    """The import script: every slide's full text, plus images of the slides that need
    them, in one request. If Gemini answers 429 with images, one retry without them."""
    deck_id = job.deck["id"]
    await store.update_job(deck_id, 15, LABEL_READING)
    paths = await _rendered_images(store, job)
    slides = import_inputs.deck_slides(job.extracted, job.slides)
    common = {"title": job.deck.get("title") or "", "duration_min": job.duration_min, "profile": job.profile}
    plan = import_inputs.plan_request(
        slides, job.budgets, available=set(paths), images_max=settings.import_images_max,
        token_budget=settings.import_token_budget, tokens_per_image=settings.tokens_per_image, **common,
    )
    images = await _load_images(store, plan.images, paths)
    system, text = plan.system, plan.text
    if len(images) != len(plan.images):
        system, text, _ = import_inputs.build(slides, job.budgets, images=[p for p, _ in images], cap=plan.cap,
                                              tokens_per_image=settings.tokens_per_image, **common)
    logger.info("Import script for %s: %d slide(s), %d image(s), about %d input tokens", deck_id, len(slides),
                len(images), plan.estimate)

    await store.update_job(deck_id, 30, LABEL_WRITING)
    schema = import_schema(len(job.slides))

    async def call(system: str, text: str, images: list[tuple[int, bytes]]) -> GenResult:
        spent.images = len(images)
        return await gateway.generate_json(
            kind="import_script", model=settings.gemini_model_main, system=system,
            contents=import_inputs.contents(text, images), schema=schema,
            media_resolution=import_inputs.MEDIA_RESOLUTION if images else None, **IMPORT_SCRIPT_CALL,
        )

    try:
        result = await call(system, text, images)
    except AIError as exc:
        if not images or not exc.rate_limited:
            raise
        spent.requests += exc.requests
        logger.info("Gemini returned 429 for %s with %d image(s); retrying once without them", deck_id, len(images))
        system, text, _ = import_inputs.build(slides, job.budgets, images=[], cap=plan.cap,
                                              tokens_per_image=settings.tokens_per_image, **common)
        result = await call(system, text, [])
    spent.add(result)
    return fit_import(in_order(result.parsed.slides), job.slides)


async def _fix_length(gateway: LLMGateway, settings: Settings, job: JobInput, fitted: list[dict[str, Any]],
                      off: list[int], spent: Spent) -> list[dict[str, Any]]:
    """One corrective call for the slides that are off; kept only if it brings the
    total closer to the target. If it fails, the first version stands (spec 6.1)."""
    total = total_words(fitted)
    fixes = [
        (i + 1, job.slides[i]["title"], fitted[i]["script"], timing.word_count(fitted[i]["script"]), job.budgets[i])
        for i in off
    ]
    system, contents = prompts.fix_prompt(job.context(), fixes, job.target, total)
    try:
        result = await gateway.generate_json(
            kind="script_fix", model=settings.gemini_model_main, system=system, contents=contents,
            schema=fix_schema([i + 1 for i in off]), **FIX_CALL,
        )
    except AIError as exc:
        spent.requests += exc.requests
        logger.info("Length fix failed (%s); keeping the first script", exc.code)
        return fitted
    spent.add(result)
    revised = [dict(s) for s in fitted]
    for fix in result.parsed.slides:
        slide = revised[fix.position - 1]
        slide["script"] = fix.script
        slide["talking_points"] = [cut(p, 60) for p in fix.talking_points][:5]
    if abs(total_words(revised) - job.target) < abs(total - job.target):
        return revised
    return fitted


def save_payload(slides: list[dict[str, Any]], fitted: list[dict[str, Any]], *,
                 imported: bool = False) -> list[dict[str, Any]]:
    """Checks every slide against the strict ScriptSlide (the database limits) and adds the ids.
    Imported slides are checked against ImportScriptSlide and keep their bullets and no layout."""
    payload = []
    for row, slide in zip(slides, fitted):
        if imported:
            checked = ImportScriptSlide.model_validate(slide).model_dump()
            payload.append({"id": row["id"], "bullets": list(row.get("bullets") or []),
                            "script": checked["script"], "talking_points": checked["talking_points"]})
            continue
        checked = ScriptSlide.model_validate(slide).model_dump(exclude_none=True)
        payload.append({
            "id": row["id"],
            "bullets": checked["bullets"],
            "script": checked["script"],
            "talking_points": checked["talking_points"],
            "layout": checked["layout"],
            "layout_data": checked["layout_data"],
        })
    return payload


async def run_script_job(store, gateway: LLMGateway, settings: Settings, *, user_id: str, presentation_id: str,
                         usage_id: int) -> None:
    """Steps 4 to 9 of spec 6.3. Never raises: every failure ends as status failed."""
    spent = Spent()
    title = "your presentation"
    link = f"/presentations/{presentation_id}/outline"
    try:
        job = await _load(store, settings, user_id=user_id, presentation_id=presentation_id)
        title = job.deck.get("title") or title
        if job.imported:
            link = f"/presentations/{presentation_id}"
        fitted = await asyncio.wait_for(_write(store, gateway, settings, job, spent), timeout=WRITE_DEADLINE_S)
        await store.save_script(presentation_id, user_id, save_payload(job.slides, fitted, imported=job.imported))
    except AIError as exc:
        spent.requests += exc.requests
        await _fail(store, user_id, presentation_id, usage_id, spent, title, exc.code, exc.usage_status, link)
        return
    except asyncio.TimeoutError:
        await _fail(store, user_id, presentation_id, usage_id, spent, title, "ai_unavailable", "error", link)
        return
    except SlidesChanged:
        await _fail(store, user_id, presentation_id, usage_id, spent, title, "slides_changed", "error", link)
        return
    except StateConflict:
        # Deleted, or swept as stuck: nothing to mark, only the reservation to release.
        logger.info("Script job for %s no longer owns the presentation", presentation_id)
        await _settle(store, usage_id, spent, ok=False, status="error")
        return
    except ValidationError:
        logger.exception("Script for %s failed the final checks", presentation_id)
        await _fail(store, user_id, presentation_id, usage_id, spent, title, "ai_bad_output", "error", link)
        return
    except (SupabaseUnavailable, AppError):
        logger.exception("Script job for %s could not reach the database", presentation_id)
        await _fail(store, user_id, presentation_id, usage_id, spent, title, "service_unavailable", "error", link)
        return
    except Exception:  # noqa: BLE001 - a bug must still end the job
        logger.exception("Script job for %s failed", presentation_id)
        await _fail(store, user_id, presentation_id, usage_id, spent, title, "internal_error", "error", link)
        return

    await _settle(store, usage_id, spent, ok=True, status="ok")
    seconds = timing.est_seconds(total_words(fitted), settings.speaking_wpm)
    await _notify(
        store, user_id, kind="content_ready", title=f"Your script for {title} is ready",
        body=f"{len(fitted)} slides, {timing.format_deck_time(seconds)}. Open it to review and practise.",
        link=f"/presentations/{presentation_id}",
    )
    logger.info("Script job done: presentation=%s requests=%d", presentation_id, spent.requests)


async def _settle(store, usage_id: int, spent: Spent, *, ok: bool, status: str) -> None:
    try:
        extra = {} if spent.images is None else {"images_sent": spent.images}
        await store.settle_ai_usage(
            usage_id, status=status, counted=ok, model=spent.model, input_tokens=spent.input_tokens,
            output_tokens=spent.output_tokens, latency_ms=spent.latency_ms, gemini_requests=min(10, spent.requests),
            **extra,
        )
    except SupabaseUnavailable as exc:
        logger.error("Could not settle ai_usage %s: %s", usage_id, exc)


async def _notify(store, user_id: str, **notification: Any) -> None:
    try:
        await store.notify(user_id, **notification)
    except SupabaseUnavailable as exc:
        logger.error("Could not send a %s notification: %s", notification.get("kind"), exc)


async def _fail(store, user_id: str, presentation_id: str, usage_id: int, spent: Spent, title: str,
                code: str, usage_status: str, link: str) -> None:
    """Status failed with the code and message, refund, and a content_failed notification."""
    logger.warning("Script job failed: presentation=%s code=%s", presentation_id, code)
    await _settle(store, usage_id, spent, ok=False, status=usage_status)
    message = JOB_MESSAGES.get(code, JOB_MESSAGES["internal_error"])
    try:
        marked = await store.fail_script_job(presentation_id, user_id, code=code, label=message)
    except SupabaseUnavailable as exc:
        logger.error("Could not mark %s failed (the sweep will): %s", presentation_id, exc)
        return
    if marked:
        await _notify(
            store, user_id, kind="content_failed", title=f"Your script for {title} could not be written",
            body=f"{message} This didn't use one of your AI generations.",
            link=link,
        )


# -- Stuck jobs ---------------------------------------------------------------

async def sweep_stuck_jobs(store) -> int:
    """Jobs lost on a restart (spec 6.3): failed, refunded and notified. Returns how many."""
    rows = await store.sweep_stuck_jobs(STUCK_AFTER_MIN, JOB_MESSAGES["interrupted"])
    for row in rows:
        await _notify(
            store, str(row["user_id"]), kind="content_failed",
            title=f"Your script for {row.get('title') or 'your presentation'} could not be written",
            body=f"{JOB_MESSAGES['interrupted']} This didn't use one of your AI generations.",
            link=f"/presentations/{row['id']}/outline",
        )
    if rows:
        logger.warning("Swept %d stuck script job(s)", len(rows))
    return len(rows)


async def sweep_forever(store, every_s: float = SWEEP_EVERY_S) -> None:
    """Runs at startup and then every minute, for the life of the app."""
    while True:
        try:
            await sweep_stuck_jobs(store)
        except Exception as exc:  # noqa: BLE001 - keep sweeping
            logger.error("Stuck-job sweep failed: %s", exc)
        await asyncio.sleep(every_s)
