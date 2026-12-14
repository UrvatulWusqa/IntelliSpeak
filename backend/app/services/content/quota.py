"""Daily AI limits (spec 6.10, FR2.8).

* Each user has two daily allowances: ``generation`` (outline, regenerate,
  script, AI script for an import) and ``refine`` (chat messages, teleprompter
  refresh).
* The whole project also has a guard below the Gemini free plan's daily limit.
* Briefs the server refuses (rule checks, or the AI's check of a new outline)
  have their own daily allowance, ``invalid_brief`` (FR2.8.5). They never use a
  generation; one the AI judged still counts toward the project guard, because
  Gemini was asked. Once it is used up, no new outline can be made that day.
* The day runs from midnight to midnight Pacific time, when Gemini's own
  limits reset, so it follows US daylight saving.

A call reserves a slot first (``reserve_ai_quota`` takes a database lock, so two
parallel requests can never both take the last slot), then calls Gemini, then
settles the reservation. Failures the user didn't cause (timeouts, server
errors, bad output, blocked content, Gemini 429s) are refunded, so nobody loses
an allowance to them.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, time, timedelta, timezone
from collections.abc import Awaitable, Callable
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from app.api.errors import AppError
from app.core.config import Settings
from app.services.llm.gemini_gateway import AIError, GenResult, LLMGateway
from app.services.supabase_gateway import QuotaExceeded, SupabaseUnavailable

logger = logging.getLogger(__name__)

PACIFIC = ZoneInfo("America/Los_Angeles")

KIND_BUCKET = {
    "outline": "generation",
    "script": "generation",
    "import_script": "generation",
    "refine": "refine",
    "points": "refine",
}
BUCKETS = ("generation", "refine")

# HTTP status for each Gemini failure code (spec 5.3).
AI_ERROR_STATUS = {"ai_busy": 429, "ai_unavailable": 503, "ai_bad_output": 502, "content_blocked": 422}

QUOTA_MESSAGES = {
    "generation": "You've used today's AI generations. They reset at midnight Pacific time.",
    "refine": "You've used today's refine messages. They reset at midnight Pacific time.",
}
BUSY_MESSAGE = "AI is busy today. Try again after the daily reset."
INVALID_BRIEF_MESSAGE = "You've sent {n} briefs that couldn't be used today, so new outlines are paused until tomorrow."


class Uncounted(Exception):
    """Raised by ``run_ai``'s ``save`` when Gemini answered properly but the user gets
    nothing to keep (a brief the AI judged unusable, FR2.2.1). The use is refunded and
    its Gemini requests still count toward the project guard. Then ``run_ai`` raises
    ``error`` if there is one, or returns ``result``."""

    def __init__(self, *, result: Any = None, error: AppError | None = None):
        super().__init__(error.code if error else "uncounted")
        self.result = result
        self.error = error


class QuotaStore(Protocol):
    async def reserve_ai_quota(
        self, *, user_id: str, kind: str, bucket: str, user_limit: int, project_limit: int, window_start: datetime
    ) -> int: ...

    async def settle_ai_usage(
        self,
        usage_id: int,
        *,
        status: str,
        counted: bool,
        model: str | None,
        input_tokens: int,
        output_tokens: int,
        latency_ms: int,
        gemini_requests: int,
    ) -> None: ...

    async def ai_usage_counts(self, user_id: str, window_start: datetime) -> dict[str, int]: ...

    async def record_invalid_brief(self, *, user_id: str, user_limit: int, window_start: datetime) -> int: ...


def _now(now: datetime | None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def window_start(now: datetime | None = None) -> datetime:
    """The most recent midnight in Pacific time, as a UTC timestamp."""
    local = _now(now).astimezone(PACIFIC)
    return datetime.combine(local.date(), time(0), tzinfo=PACIFIC).astimezone(timezone.utc)


def resets_at(now: datetime | None = None) -> datetime:
    """The next midnight in Pacific time, as a UTC timestamp."""
    local = _now(now).astimezone(PACIFIC)
    return datetime.combine(local.date() + timedelta(days=1), time(0), tzinfo=PACIFIC).astimezone(timezone.utc)


def bucket_limit(settings: Settings, bucket: str) -> int:
    return settings.user_daily_generations if bucket == "generation" else settings.user_daily_refines


def _reset_details(now: datetime) -> tuple[dict[str, Any], dict[str, str]]:
    reset = resets_at(now)
    seconds = max(1, math.ceil((reset - now).total_seconds()))
    return {"resets_at": reset.isoformat()}, {"Retry-After": str(seconds)}


def quota_error(exc: QuotaExceeded, bucket: str, now: datetime) -> AppError:
    """The 429 for a refused reservation: the user's own limit, or the project guard (``ai_busy``)."""
    extra, headers = _reset_details(now)
    if exc.scope == "user":
        return AppError(429, "ai_quota_exceeded", QUOTA_MESSAGES[bucket], extra={**extra, "bucket": bucket}, headers=headers)
    return AppError(429, "ai_busy", BUSY_MESSAGE, extra=extra, headers=headers)


async def reserve(
    store: QuotaStore, settings: Settings, *, user_id: str, kind: str, now: datetime | None = None
) -> int:
    """Reserves one use of ``kind``'s allowance and returns the ``ai_usage`` id."""
    now = _now(now)
    bucket = KIND_BUCKET[kind]
    try:
        return await store.reserve_ai_quota(
            user_id=user_id,
            kind=kind,
            bucket=bucket,
            user_limit=bucket_limit(settings, bucket),
            project_limit=settings.project_daily_requests,
            window_start=window_start(now),
        )
    except QuotaExceeded as exc:
        raise quota_error(exc, bucket, now) from exc
    except SupabaseUnavailable as exc:
        logger.error("Could not reserve AI quota: %s", exc)
        raise AppError(503, "service_unavailable") from exc


def invalid_brief_error(settings: Settings, now: datetime) -> AppError:
    """The 429 once the day's invalid briefs are used up (FR2.8.5)."""
    extra, headers = _reset_details(now)
    limit = settings.user_daily_invalid_briefs
    return AppError(429, "invalid_brief_limit", INVALID_BRIEF_MESSAGE.format(n=limit),
                    extra={**extra, "limit": limit}, headers=headers)


async def check_invalid_briefs(store: QuotaStore, settings: Settings, *, user_id: str,
                               now: datetime | None = None) -> None:
    """Raises ``invalid_brief_limit`` once the user has sent the day's allowance of
    invalid briefs: from then on no new outline is made that day, even from a clear brief."""
    now = _now(now)
    try:
        counts = await store.ai_usage_counts(user_id, window_start(now))
    except SupabaseUnavailable as exc:
        logger.error("Could not read invalid briefs: %s", exc)
        raise AppError(503, "service_unavailable") from exc
    if counts.get("invalid_brief", 0) >= settings.user_daily_invalid_briefs:
        raise invalid_brief_error(settings, now)


async def record_invalid_brief(store: QuotaStore, settings: Settings, *, user_id: str,
                               now: datetime | None = None) -> None:
    """Counts one brief the server refused. Raises ``invalid_brief_limit`` instead when the
    user has already sent the day's allowance of them, so that brief isn't counted."""
    now = _now(now)
    try:
        await store.record_invalid_brief(user_id=user_id, user_limit=settings.user_daily_invalid_briefs,
                                         window_start=window_start(now))
    except QuotaExceeded as exc:
        raise invalid_brief_error(settings, now) from exc
    except SupabaseUnavailable as exc:
        logger.error("Could not record an invalid brief: %s", exc)
        raise AppError(503, "service_unavailable") from exc


async def _settle(store: QuotaStore, usage_id: int, **fields: Any) -> None:
    # A failed settle must not fail the request: at worst the reservation stays
    # counted (a successful call) or the refund is lost (a failed one).
    try:
        await store.settle_ai_usage(usage_id, **fields)
    except SupabaseUnavailable as exc:
        logger.error("Could not settle ai_usage %s: %s", usage_id, exc)


def ai_error(exc: AIError, now: datetime | None = None) -> AppError:
    """The spec 5.3 reply for a failed Gemini call; ai_busy carries the reset time."""
    extra: dict[str, Any] = {}
    headers = None
    detail = None
    if exc.code == "ai_busy":
        extra, headers = _reset_details(_now(now))
        detail = BUSY_MESSAGE
    return AppError(AI_ERROR_STATUS.get(exc.code, 503), exc.code, detail, extra=extra, headers=headers)


async def settle(store: QuotaStore, usage_id: int, **fields: Any) -> None:
    """Public form of ``_settle`` for flows that make several calls on one reservation."""
    await _settle(store, usage_id, **fields)


async def run_ai(
    store: QuotaStore,
    gateway: LLMGateway,
    settings: Settings,
    *,
    user_id: str,
    kind: str,
    now: datetime | None = None,
    save: Callable[[GenResult], Awaitable[Any]] | None = None,
    **call: Any,
) -> Any:
    """Reserve, call Gemini, settle. Raises ``AppError`` with the spec 5.3 code on failure.

    Returns the ``GenResult``, or what ``save`` returns when it is given. ``save``
    stores the result; if it fails, the use is refunded too (spec 6.2, step 6),
    because the user got nothing for it.
    """
    usage_id = await reserve(store, settings, user_id=user_id, kind=kind, now=now)
    try:
        result = await gateway.generate_json(kind=kind, **call)
    except AIError as exc:
        await _settle(
            store,
            usage_id,
            status=exc.usage_status,
            counted=False,
            model=call.get("model"),
            input_tokens=0,
            output_tokens=0,
            latency_ms=0,
            gemini_requests=exc.requests,
        )
        raise ai_error(exc, now) from exc
    except Exception:
        # A bug on our side: refund, then let it surface as a 500.
        await _settle(
            store, usage_id, status="error", counted=False, model=call.get("model"),
            input_tokens=0, output_tokens=0, latency_ms=0, gemini_requests=1,
        )
        raise

    if save is not None:
        try:
            saved = await save(result)
        except Uncounted as exc:
            await _settle(
                store, usage_id, status="ok", counted=False, model=result.model,
                input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                latency_ms=result.latency_ms, gemini_requests=result.requests,
            )
            if exc.error is not None:
                raise exc.error from None
            return exc.result
        except Exception:
            await _settle(
                store, usage_id, status="error", counted=False, model=result.model,
                input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                latency_ms=result.latency_ms, gemini_requests=result.requests,
            )
            raise

    await _settle(
        store,
        usage_id,
        status="ok",
        counted=True,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        latency_ms=result.latency_ms,
        gemini_requests=result.requests,
    )
    return saved if save is not None else result


async def get_usage(store: QuotaStore, settings: Settings, *, user_id: str, now: datetime | None = None) -> dict:
    """Body of ``GET /api/content/usage``."""
    now = _now(now)
    try:
        counts = await store.ai_usage_counts(user_id, window_start(now))
    except SupabaseUnavailable as exc:
        logger.error("Could not read AI usage: %s", exc)
        raise AppError(503, "service_unavailable") from exc
    reset = resets_at(now)
    usage = {
        bucket: {"used": counts.get(bucket, 0), "limit": bucket_limit(settings, bucket), "resets_at": reset}
        for bucket in BUCKETS
    }
    usage["invalid_briefs"] = {"used": counts.get("invalid_brief", 0), "limit": settings.user_daily_invalid_briefs,
                               "resets_at": reset}
    return usage
