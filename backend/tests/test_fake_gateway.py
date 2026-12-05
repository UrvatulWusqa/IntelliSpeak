"""FakeGateway: fixture playback for tests and GEMINI_FAKE demo mode."""

import asyncio
from pathlib import Path

import pytest

from app.core import config
from app.schemas.content import OutlineOut, PointsOut
from app.services.llm import gemini_gateway
from app.services.llm.fake_gateway import FakeGateway
from app.services.llm.gemini_gateway import AIError

FIXTURES = Path(__file__).parent / "fixtures" / "gemini"


def call(gateway, kind, schema):
    return asyncio.run(
        gateway.generate_json(
            kind=kind, model="m", system="s", contents=["c"], schema=schema,
            temperature=0.5, max_output_tokens=100, timeout_s=1,
        )
    )


def test_plays_back_the_recorded_outline():
    result = call(FakeGateway(fixtures_dir=FIXTURES), "outline", OutlineOut)
    assert isinstance(result.parsed, OutlineOut)
    assert len(result.parsed.slides) == 9
    assert result.parsed.slides[0].title == "Scrolling into the night"
    assert (result.input_tokens, result.output_tokens, result.requests) == (612, 418, 1)
    assert result.model == "fake:m"


def test_queued_replies_come_first_and_calls_are_recorded():
    fake = FakeGateway(fixtures_dir=FIXTURES)
    fake.queue("points", {"talking_points": ["One", "Two", "Three"]})
    assert call(fake, "points", PointsOut).parsed.talking_points == ["One", "Two", "Three"]
    assert fake.calls[0]["kind"] == "points"
    assert fake.calls[0]["schema"] is PointsOut


def test_queued_errors_are_raised():
    fake = FakeGateway()
    fake.queue("outline", AIError("ai_busy", requests=1))
    with pytest.raises(AIError) as exc:
        call(fake, "outline", OutlineOut)
    assert exc.value.code == "ai_busy"


def test_reply_that_breaks_the_schema_is_bad_output():
    fake = FakeGateway({"outline": [{"slides": [{"title": "Too few"}]}]})
    with pytest.raises(AIError) as exc:
        call(fake, "outline", OutlineOut)
    assert exc.value.code == "ai_bad_output"


def test_missing_reply_is_unavailable():
    with pytest.raises(AIError) as exc:
        call(FakeGateway(fixtures_dir=FIXTURES), "no_such_kind", OutlineOut)
    assert exc.value.code == "ai_unavailable"


def test_gemini_fake_setting_selects_the_fake(monkeypatch):
    monkeypatch.setenv("GEMINI_FAKE", "1")
    config.get_settings.cache_clear()
    gemini_gateway._gateway = None
    try:
        assert isinstance(gemini_gateway.get_llm_gateway(), FakeGateway)
    finally:
        gemini_gateway._gateway = None
        config.get_settings.cache_clear()
