"""The one place that calls Gemini (spec 7.1 and 7.2).

Every Gemini call goes through ``GeminiGateway.generate_json``, which asks for
JSON matching a Pydantic schema, validates the reply a second time, and applies
the failure rules in one place:

=================================  ==========================================  =================
Gemini outcome                     What happens                                Error code
=================================  ==========================================  =================
Timeout, network error, 5xx        One retry after 2 seconds                   ai_unavailable
429                                No retry                                    ai_busy
Prompt blocked or SAFETY finish    No retry                                    content_blocked
Invalid JSON or schema mismatch    One corrective retry quoting the error      ai_bad_output
MAX_TOKENS finish                  One corrective retry asking for less text   ai_bad_output
=================================  ==========================================  =================

Each retry is a separate Gemini request. ``GenResult.requests`` and
``AIError.requests`` report how many were made, so the project-wide daily
limit counts them all, while the user is charged one use per call.

Logs record kinds, models, token counts and error codes, never prompts or replies.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol

from pydantic import BaseModel, ValidationError

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

TRANSIENT_RETRY_DELAY_S = 2.0
GEMINI_429 = "Gemini returned 429"
RATE_LIMIT_MAX_WAIT_S = 10.0
CORRECTION = "Your last reply was invalid: {error}. Reply again with valid JSON only."
TOO_LONG = "it was cut off because it was too long; use shorter text so the whole reply fits"

# ai_usage.status to record when a call fails with each code.
FAILURE_STATUS = {"ai_busy": "busy", "content_blocked": "blocked"}


class AIError(Exception):
    """A Gemini call failed. ``code`` is one of the spec 5.3 codes."""

    def __init__(self, code: str, *, requests: int = 0, reason: str = ""):
        super().__init__(f"{code}: {reason}" if reason else code)
        self.code = code
        self.requests = requests
        self.reason = reason

    @property
    def usage_status(self) -> str:
        return FAILURE_STATUS.get(self.code, "error")

    @property
    def rate_limited(self) -> bool:
        """Gemini itself answered 429 (not our own per-minute limiter)."""
        return self.code == "ai_busy" and self.reason == GEMINI_429


@dataclass(frozen=True)
class ImagePart:
    """An inline image in a request's contents (only the import script sends them)."""
    data: bytes
    mime_type: str = "image/png"


Content = str | ImagePart


@dataclass(frozen=True)
class GenResult:
    parsed: BaseModel
    input_tokens: int
    output_tokens: int
    latency_ms: int
    requests: int
    model: str


class LLMGateway(Protocol):
    async def generate_json(
        self,
        *,
        kind: str,
        model: str,
        system: str,
        contents: list[Content],
        schema: type[BaseModel],
        temperature: float,
        max_output_tokens: int,
        timeout_s: float,
        thinking_budget: int | None = None,
        media_resolution: str | None = None,
    ) -> GenResult: ...


class RateLimiter:
    """Token bucket for the project's per-minute Gemini limit (spec 6.10).

    A call waits for a free slot for up to ``max_wait`` seconds, then fails with
    ``ai_busy`` rather than keeping the user waiting.
    """

    def __init__(
        self,
        rpm: int,
        *,
        max_wait: float = RATE_LIMIT_MAX_WAIT_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ):
        self.capacity = max(1, rpm)
        self.rate = self.capacity / 60.0  # tokens per second
        self.tokens = float(self.capacity)
        self.max_wait = max_wait
        self.clock = clock
        self.sleep = sleep
        self.updated = clock()
        self._lock = asyncio.Lock()

    def _refill(self) -> None:
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now

    async def acquire(self, *, requests_so_far: int = 0) -> None:
        async with self._lock:
            self._refill()
            if self.tokens < 1:
                wait = (1 - self.tokens) / self.rate
                if wait > self.max_wait:
                    raise AIError("ai_busy", requests=requests_so_far, reason="per-minute limit")
                await self.sleep(wait)
                self._refill()
            self.tokens -= 1


def _is_transient(exc: BaseException) -> bool:
    """Timeouts, connection problems and Gemini server errors."""
    from google.genai import errors

    if isinstance(exc, errors.APIError):
        return (exc.code or 0) >= 500 or exc.code == 408
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError, OSError)):
        return True
    # The SDK's HTTP clients (httpx / httpx2 / aiohttp) raise their own network errors.
    return type(exc).__module__.split(".")[0] in {"httpx", "httpx2", "httpcore", "httpcore2", "aiohttp"}


def _validation_summary(exc: ValidationError) -> str:
    """A short description of what was wrong, without echoing the reply's text."""
    parts = []
    for err in exc.errors(include_input=False)[:5]:
        loc = ".".join(str(p) for p in err.get("loc", ())) or "reply"
        parts.append(f"{loc}: {err.get('msg', 'invalid')}")
    return "; ".join(parts) or "the reply did not match the schema"


def _usage(response: Any) -> tuple[int, int]:
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return 0, 0
    output = (getattr(meta, "candidates_token_count", 0) or 0) + (getattr(meta, "thoughts_token_count", 0) or 0)
    return getattr(meta, "prompt_token_count", 0) or 0, output


class GeminiGateway:
    def __init__(
        self,
        settings: Settings,
        *,
        client: Any = None,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ):
        self.settings = settings
        self._client = client
        self.limiter = limiter or RateLimiter(settings.gemini_rpm)
        self.sleep = sleep

    def _get_client(self) -> Any:
        if self._client is None:
            if not self.settings.gemini_api_key:
                logger.error("GEMINI_API_KEY is not set; AI features are unavailable")
                raise AIError("ai_unavailable", reason="no API key")
            from google import genai

            self._client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._client

    async def aclose(self) -> None:
        aio = getattr(self._client, "aio", None)
        if aio is not None and hasattr(aio, "aclose"):
            await aio.aclose()

    async def generate_json(
        self,
        *,
        kind: str,
        model: str,
        system: str,
        contents: list[Content],
        schema: type[BaseModel],
        temperature: float,
        max_output_tokens: int,
        timeout_s: float,
        thinking_budget: int | None = None,
        media_resolution: str | None = None,
    ) -> GenResult:
        """``thinking_budget`` caps the model's hidden reasoning tokens, which on 2.5
        models count toward ``max_output_tokens``; long replies (the script) set it so
        reasoning can't crowd out the answer. ``contents`` may hold ``ImagePart``s, sent
        inline; ``media_resolution`` (e.g. "MEDIA_RESOLUTION_LOW") sets how many tokens
        each image costs."""
        from google.genai import errors, types

        client = self._get_client()
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            response_mime_type="application/json",
            response_schema=schema,
            thinking_config=(
                types.ThinkingConfig(thinking_budget=thinking_budget) if thinking_budget is not None else None
            ),
            media_resolution=types.MediaResolution(media_resolution) if media_resolution else None,
        )

        started = time.monotonic()
        base_contents = [
            types.Part.from_bytes(data=c.data, mime_type=c.mime_type) if isinstance(c, ImagePart) else c
            for c in contents
        ]
        request_contents = list(base_contents)
        requests = input_tokens = output_tokens = 0
        retried_transient = corrected = False

        while True:
            await self.limiter.acquire(requests_so_far=requests)
            requests += 1
            try:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(model=model, contents=request_contents, config=config),
                    timeout=timeout_s,
                )
            except errors.APIError as exc:
                if exc.code == 429:
                    self._log_failure(kind, model, "ai_busy", requests)
                    raise AIError("ai_busy", requests=requests, reason=GEMINI_429) from exc
                if not _is_transient(exc):
                    # 400/403 and similar: a problem on our side (key, model name, schema), not the user's.
                    self._log_failure(kind, model, "ai_unavailable", requests, f"HTTP {exc.code}")
                    raise AIError("ai_unavailable", requests=requests, reason=f"HTTP {exc.code}") from exc
                if retried_transient:
                    self._log_failure(kind, model, "ai_unavailable", requests, f"HTTP {exc.code}")
                    raise AIError("ai_unavailable", requests=requests, reason=f"HTTP {exc.code}") from exc
                retried_transient = True
                await self.sleep(TRANSIENT_RETRY_DELAY_S)
                continue
            except Exception as exc:  # noqa: BLE001 - classified just below
                if not _is_transient(exc):
                    raise
                if retried_transient:
                    self._log_failure(kind, model, "ai_unavailable", requests, type(exc).__name__)
                    raise AIError("ai_unavailable", requests=requests, reason=type(exc).__name__) from exc
                retried_transient = True
                await self.sleep(TRANSIENT_RETRY_DELAY_S)
                continue

            used_in, used_out = _usage(response)
            input_tokens += used_in
            output_tokens += used_out

            feedback = getattr(response, "prompt_feedback", None)
            if feedback is not None and getattr(feedback, "block_reason", None):
                self._log_failure(kind, model, "content_blocked", requests, "prompt blocked")
                raise AIError("content_blocked", requests=requests, reason="prompt blocked")

            candidates = getattr(response, "candidates", None) or []
            finish = getattr(candidates[0], "finish_reason", None) if candidates else None
            if finish in {
                types.FinishReason.SAFETY,
                types.FinishReason.BLOCKLIST,
                types.FinishReason.PROHIBITED_CONTENT,
                types.FinishReason.SPII,
            }:
                self._log_failure(kind, model, "content_blocked", requests, str(finish))
                raise AIError("content_blocked", requests=requests, reason=str(finish))

            problem: str | None = None
            parsed: BaseModel | None = None
            if finish == types.FinishReason.MAX_TOKENS:
                problem = TOO_LONG
            else:
                text = getattr(response, "text", None)
                if not text:
                    problem = "the reply was empty"
                else:
                    try:
                        parsed = schema.model_validate_json(text)
                    except ValidationError as exc:
                        problem = _validation_summary(exc)

            if parsed is not None:
                latency_ms = int((time.monotonic() - started) * 1000)
                logger.info(
                    "gemini %s ok: model=%s requests=%d in=%d out=%d latency_ms=%d",
                    kind, model, requests, input_tokens, output_tokens, latency_ms,
                )
                return GenResult(parsed, input_tokens, output_tokens, latency_ms, requests, model)

            if corrected:
                self._log_failure(kind, model, "ai_bad_output", requests)
                raise AIError("ai_bad_output", requests=requests, reason="invalid after correction")
            corrected = True
            request_contents = [*base_contents, CORRECTION.format(error=problem)]

    @staticmethod
    def _log_failure(kind: str, model: str, code: str, requests: int, reason: str = "") -> None:
        logger.warning("gemini %s failed: model=%s code=%s requests=%d %s", kind, model, code, requests, reason)


_gateway: LLMGateway | None = None


def get_llm_gateway() -> LLMGateway:
    """FastAPI dependency. Tests override it; ``GEMINI_FAKE=1`` plays back recorded replies."""
    global _gateway
    if _gateway is None:
        settings = get_settings()
        if settings.gemini_fake:
            from app.services.llm.fake_gateway import FakeGateway

            logger.warning("GEMINI_FAKE is on: AI replies are recorded examples, not real Gemini output")
            _gateway = FakeGateway(fixtures_dir=settings.gemini_fixtures_dir)
        else:
            _gateway = GeminiGateway(settings)
    return _gateway


async def close_llm_gateway() -> None:
    global _gateway
    if _gateway is not None and hasattr(_gateway, "aclose"):
        await _gateway.aclose()
    _gateway = None
