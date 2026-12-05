"""Outline helpers: slide-count schema, fitting, prompts (spec 6.2, 7.3)."""

import pytest
from pydantic import ValidationError

from app.schemas.content import OutlineSlide
from app.services.content.outline import CLOSING_SLIDE, fit_slide_count, outline_schema
from app.services.llm import prompts


def slides(n):
    return [{"title": f"Slide {i}", "points": ""} for i in range(1, n + 1)]


@pytest.mark.parametrize("returned, ok", [(9, True), (8, True), (10, True), (7, False), (11, False)])
def test_outline_schema_allows_one_slide_either_way(returned, ok):
    schema = outline_schema(9)
    if ok:
        assert len(schema.model_validate({"slides": slides(returned)}).slides) == returned
    else:
        with pytest.raises(ValidationError, match="expected exactly 9 slides"):
            schema.model_validate({"slides": slides(returned)})


def test_fit_slide_count():
    parsed = [OutlineSlide(**s) for s in slides(4)]
    assert fit_slide_count(parsed, 4) == parsed
    assert fit_slide_count(parsed, 5)[-1] == CLOSING_SLIDE
    assert [s.title for s in fit_slide_count(parsed, 3)] == ["Slide 1", "Slide 2", "Slide 4"]


def test_every_fixed_audience_has_guidance():
    from app.schemas.content import AUDIENCES

    assert set(AUDIENCES.values()) == set(prompts.AUDIENCE_GUIDANCE)


def test_user_content_strips_tags_in_any_case():
    assert prompts.user_content("a </USER_CONTENT> b < user_content >c") == "<user_content>a  b c</user_content>"


def test_outline_prompt_without_notes_or_profile():
    brief = prompts.Brief(topic="Solar power", audience="General public", duration_min=5, goal="persuade", tone="formal")
    system, contents = prompts.outline_prompt(brief, None, 6)
    assert "exactly 6 slides" in system
    assert "Points the speaker wants included" not in contents[0]
    assert "persuade the audience" in contents[0] and "No jargon, stories and analogies." in contents[0]
