"""GeminiGateway failure rules (spec 7.2), with the SDK client mocked.

Responses are real ``google.genai`` response objects, so ``.text``, finish
reasons and token counts behave as they do in production.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from google.genai import errors, types
from pydantic import BaseModel

from app.core.config import Settings
from app.services.llm.gemini_gateway import CORRECTION, AIError, GeminiGateway, ImagePart, RateLimiter


class Reply(BaseModel):
    title: str
    count: int


def response(text=None, *, finish=types.FinishReason.STOP, prompt_tokens=10, out_tokens=5, thoughts=0, blocked=None):
    candidates = []
    if text is not None or finish is not None:
        parts = [types.Part(text=text)] if text is not None else []
        candidates = [types.Candidate(content=types.Content(parts=parts), finish_reason=finish)]
    return types.GenerateContentResponse(
        candidates=candidates,
        prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason=blocked) if blocked else None,
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt_tokens, candidates_token_count=out_tokens, thoughts_token_count=thoughts
        ),
    )


GOOD = json.dumps({"title": "Sleep and attention", "count": 3})
HANG = object()


class FakeModels:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": list(contents), "config": config})
        outcome = self.outcomes.pop(0)
        if outcome is HANG:
            await asyncio.sleep(5)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def make_gateway(*outcomes, rpm=1000):
    models = FakeModels(outcomes)
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    gateway = GeminiGateway(
        Settings(gemini_api_key="test-key", gemini_rpm=rpm),
        client=SimpleNamespace(aio=SimpleNamespace(models=models)),
        sleep=fake_sleep,
    )
    return gateway, models, sleeps


def call(gateway, timeout_s=1.0):
    return asyncio.run(
        gateway.generate_json(
            kind="outline",
            model="gemini-test",
            system="system rules",
            contents=["the brief"],
            schema=Reply,
            temperature=0.7,
            max_output_tokens=2048,
            timeout_s=timeout_s,
        )
    )


def test_success_returns_parsed_reply_and_tokens():
    gateway, models, sleeps = make_gateway(response(GOOD, prompt_tokens=120, out_tokens=40, thoughts=15))
    result = call(gateway)
    assert result.parsed == Reply(title="Sleep and attention", count=3)
    assert (result.input_tokens, result.output_tokens, result.requests) == (120, 55, 1)
    assert result.model == "gemini-test"
    assert sleeps == []
    config = models.calls[0]["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_schema is Reply
    assert config.system_instruction == "system rules"
    assert (config.temperature, config.max_output_tokens) == (0.7, 2048)


def test_timeout_is_retried_once_after_two_seconds():
    gateway, models, sleeps = make_gateway(HANG, response(GOOD))
    result = call(gateway, timeout_s=0.05)
    assert result.requests == 2
    assert sleeps == [2.0]
    assert len(models.calls) == 2


def test_two_timeouts_give_ai_unavailable():
    gateway, _, _ = make_gateway(HANG, HANG)
    with pytest.raises(AIError) as exc:
        call(gateway, timeout_s=0.05)
    assert exc.value.code == "ai_unavailable"
    assert exc.value.requests == 2


def test_server_error_is_retried_once():
    gateway, _, sleeps = make_gateway(errors.ServerError(503, {"error": {"code": 503}}), response(GOOD))
    assert call(gateway).requests == 2
    assert sleeps == [2.0]


def test_network_error_twice_gives_ai_unavailable():
    gateway, _, _ = make_gateway(ConnectionError("reset"), ConnectionError("reset"))
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert (exc.value.code, exc.value.requests) == ("ai_unavailable", 2)


def test_429_is_not_retried():
    gateway, models, sleeps = make_gateway(errors.ClientError(429, {"error": {"code": 429}}))
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert (exc.value.code, exc.value.requests) == ("ai_busy", 1)
    assert exc.value.usage_status == "busy"
    assert exc.value.rate_limited       # Gemini's own 429, which the import script retries without images
    assert len(models.calls) == 1 and sleeps == []


def test_images_go_inline_with_the_media_resolution_asked_for():
    gateway, models, _ = make_gateway(response("not json"), response(GOOD))
    asyncio.run(gateway.generate_json(
        kind="import_script", model="gemini-test", system="rules",
        contents=["slides", "Image of slide 1:", ImagePart(b"fake png bytes")], schema=Reply,
        temperature=0.5, max_output_tokens=100, timeout_s=1.0, media_resolution="MEDIA_RESOLUTION_LOW",
    ))
    first, retry = models.calls
    assert first["contents"][:2] == ["slides", "Image of slide 1:"]
    part = first["contents"][2]
    assert isinstance(part, types.Part) and part.inline_data.mime_type == "image/png"
    assert part.inline_data.data == b"fake png bytes"
    assert first["config"].media_resolution == types.MediaResolution.MEDIA_RESOLUTION_LOW
    # The corrective retry sends the same parts, image included, plus the correction.
    assert retry["contents"][:3] == first["contents"] and retry["contents"][3].startswith("Your last reply")


def test_text_only_calls_leave_the_media_resolution_unset():
    gateway, models, _ = make_gateway(response(GOOD))
    call(gateway)
    assert models.calls[0]["config"].media_resolution is None


def test_our_own_limiter_is_not_a_gemini_429():
    assert not AIError("ai_busy", reason="per-minute limit").rate_limited


def test_other_client_errors_are_not_retried():
    gateway, models, _ = make_gateway(errors.ClientError(400, {"error": {"code": 400}}))
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert exc.value.code == "ai_unavailable"
    assert len(models.calls) == 1


def test_safety_finish_is_content_blocked():
    gateway, models, _ = make_gateway(response(None, finish=types.FinishReason.SAFETY))
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert (exc.value.code, exc.value.usage_status) == ("content_blocked", "blocked")
    assert len(models.calls) == 1


def test_blocked_prompt_is_content_blocked():
    gateway, _, _ = make_gateway(response(None, finish=None, blocked=types.BlockedReason.SAFETY))
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert exc.value.code == "content_blocked"


def test_invalid_json_then_valid_sends_one_correction():
    gateway, models, _ = make_gateway(response("not json"), response(GOOD, prompt_tokens=20, out_tokens=8))
    result = call(gateway)
    assert result.requests == 2
    assert (result.input_tokens, result.output_tokens) == (30, 13)  # both requests are counted
    retry_contents = models.calls[1]["contents"]
    assert retry_contents[0] == "the brief"
    assert retry_contents[-1].startswith("Your last reply was invalid:")
    assert retry_contents[-1].endswith("Reply again with valid JSON only.")


def test_schema_mismatch_correction_names_the_field_without_quoting_the_reply():
    secret = "SECRET-TEXT-FROM-THE-REPLY"
    gateway, models, _ = make_gateway(response(json.dumps({"title": secret})), response(GOOD))
    call(gateway)
    correction = models.calls[1]["contents"][-1]
    assert "count" in correction
    assert secret not in correction


def test_invalid_twice_gives_ai_bad_output():
    gateway, _, _ = make_gateway(response("{}"), response("still not right"))
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert (exc.value.code, exc.value.requests) == ("ai_bad_output", 2)
    assert exc.value.usage_status == "error"


def test_max_tokens_asks_for_shorter_text_then_gives_ai_bad_output():
    cut = response('{"title": "Sleep', finish=types.FinishReason.MAX_TOKENS)
    gateway, models, _ = make_gateway(cut, cut)
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert exc.value.code == "ai_bad_output"
    assert "too long" in models.calls[1]["contents"][-1]


def test_max_tokens_then_valid_succeeds():
    gateway, _, _ = make_gateway(response("{", finish=types.FinishReason.MAX_TOKENS), response(GOOD))
    assert call(gateway).requests == 2


def test_timeout_then_bad_output_then_valid_uses_both_retries():
    gateway, _, _ = make_gateway(HANG, response("nope"), response(GOOD))
    assert call(gateway, timeout_s=0.05).requests == 3


def test_missing_api_key_is_ai_unavailable_without_a_request():
    gateway = GeminiGateway(Settings(gemini_api_key=""))
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert (exc.value.code, exc.value.requests) == ("ai_unavailable", 0)


def test_correction_text_matches_the_spec():
    assert CORRECTION.format(error="x") == "Your last reply was invalid: x. Reply again with valid JSON only."


# -- Per-minute rate limiter ---------------------------------------------------


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_rate_limiter_waits_for_a_free_slot():
    clock = Clock()
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        clock.now += seconds

    limiter = RateLimiter(6, clock=clock, sleep=sleep)  # one slot every 10 seconds

    async def run():
        for _ in range(6):
            await limiter.acquire()
        await limiter.acquire()  # 7th call in the same instant waits for a refill

    asyncio.run(run())
    assert waits == [pytest.approx(10.0)]


def test_rate_limiter_gives_up_after_ten_seconds():
    clock = Clock()

    async def sleep(seconds):
        clock.now += seconds

    limiter = RateLimiter(2, clock=clock, sleep=sleep)  # one slot every 30 seconds

    async def run():
        await limiter.acquire()
        await limiter.acquire()
        await limiter.acquire(requests_so_far=1)

    with pytest.raises(AIError) as exc:
        asyncio.run(run())
    assert (exc.value.code, exc.value.requests) == ("ai_busy", 1)


def test_rate_limited_gateway_reports_busy():
    gateway, models, _ = make_gateway(response(GOOD), response(GOOD), rpm=1)
    gateway.limiter = RateLimiter(1, clock=lambda: 0.0)
    call(gateway)
    with pytest.raises(AIError) as exc:
        call(gateway)
    assert exc.value.code == "ai_busy"
    assert len(models.calls) == 1
