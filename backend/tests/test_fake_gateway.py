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


# -- Demo mode fits the recorded deck to any length -----------------------------------

def call_with(gateway, kind, schema, contents):
    return asyncio.run(gateway.generate_json(
        kind=kind, model="m", system="s", contents=contents, schema=schema,
        temperature=0.5, max_output_tokens=100, timeout_s=1,
    ))


@pytest.mark.parametrize("minutes", [3, 5, 8, 20])
def test_the_recorded_outline_and_script_fit_the_requested_length(minutes):
    from app.services.content import timing
    from app.services.content.outline import outline_schema
    from app.services.content.script_job import script_schema
    from app.services.llm import prompts

    n = timing.slide_count(minutes)
    fake = FakeGateway(fixtures_dir=FIXTURES)
    brief = prompts.Brief("Sleep and screens", "Classmates", minutes, "inform", "conversational")
    _, contents = prompts.outline_prompt(brief, None, n)
    outline = call_with(fake, "outline", outline_schema(n), contents).parsed
    assert len(outline.slides) == n
    assert outline.slides[0].title == "Scrolling into the night"
    assert outline.slides[-1].title == "Your one change this week"
    _, contents = prompts.script_prompt(brief, None, [(s.title, s.points) for s in outline.slides], [100] * n)
    script = call_with(fake, "script", script_schema(n), contents).parsed
    assert [s.position for s in script.slides] == list(range(1, n + 1))


def test_an_import_script_in_demo_mode_uses_the_recorded_script():
    from app.services.content.script_job import import_schema

    result = call_with(FakeGateway(fixtures_dir=FIXTURES), "import_script", import_schema(4),
                       ["Write scripts for exactly 4 slides, about 400 words in total."])
    assert [s.position for s in result.parsed.slides] == [1, 2, 3, 4]


def test_queued_replies_are_never_resized():
    fake = FakeGateway({"outline": [{"slides": [{"title": f"Slide {i}", "points": "p"} for i in range(4)]}]})
    result = call_with(fake, "outline", OutlineOut, ["Write exactly 9 slides."])
    assert len(result.parsed.slides) == 4
