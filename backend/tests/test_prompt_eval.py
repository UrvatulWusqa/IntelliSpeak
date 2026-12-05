"""The prompt check harness (tests/prompt_eval), run with FakeGateway: no API calls."""

import asyncio

import pytest

from app.core.config import Settings
from app.services.content import timing
from app.services.llm.fake_gateway import FakeGateway
from app.services.llm.gemini_gateway import AIError
from tests import prompt_eval
from tests.prompt_eval import figures, invented_figures, load_briefs, render_report, run_all, run_brief

SETTINGS = Settings(supabase_url="https://example.supabase.co", gemini_api_key="")
BRIEFS = {b["id"]: b for b in load_briefs()}


def outline(n):
    return {"slides": [{"title": f"Slide title {i}", "points": f"Key point {i}"} for i in range(1, n + 1)]}


def script(budgets, extra=""):
    slides = []
    for i, budget in enumerate(budgets, 1):
        text = " ".join(["word"] * (budget - 1)) + " end."
        slides.append({"position": i, "layout": "points", "layout_data": None, "bullets": [f"Bullet {i}"],
                       "script": (f"So, {extra} " if extra and i == 2 else "Now ") + text,
                       "talking_points": ["one", "two", "three"]})
    return {"slides": slides}


def plan(brief_id):
    raw = BRIEFS[brief_id]
    n = timing.slide_count(raw["duration_min"])
    return raw, n, timing.slide_budgets(timing.target_words(raw["duration_min"], SETTINGS.speaking_wpm), n)


def run(coro):
    return asyncio.run(coro)


def test_the_brief_set_covers_what_the_spec_asks_for():
    briefs = list(BRIEFS.values())
    assert len(briefs) == 10 and len(BRIEFS) == 10
    assert {b["goal"] for b in briefs} == {"inform", "persuade", "teach", "pitch"}
    minutes = [b["duration_min"] for b in briefs]
    assert min(minutes) == 3 and max(minutes) == 20
    assert len({b["audience"] for b in briefs}) >= 6
    levels = {(b.get("profile") or {}).get("skill_level") for b in briefs}
    assert {"beginner", "advanced"} <= levels


@pytest.mark.parametrize("text, expected", [
    ("Here are 3 tips.", []),
    ("About 12 slides and 3.5 hours.", ["12", "3.5"]),
    ("Nearly 40% agree, and seventy percent disagree.", ["40%", "seventy percent"]),
    ("Over 2 million people.", ["2"]),
    ("In 1450 the press arrived.", ["1450"]),
])
def test_figures(text, expected):
    assert figures(text) == expected


def test_figures_from_the_brief_are_allowed():
    raw = BRIEFS["b03"]           # notes: 300 students, 62%, 1,500 dollars
    assert invented_figures(["Our survey of 300 students: 62 percent want a ban.", "Each costs 1500 dollars."], raw) == []
    assert invented_figures(["About 85% of bottles are never recycled."], raw) == ["85%"]
    assert invented_figures(["A 10 minute talk."], raw) == []      # the talk's own length


def test_a_good_run_passes_every_automatic_check():
    raw, n, budgets = plan("b04")
    fake = FakeGateway({"outline": [outline(n)], "script": [script(budgets)]})
    result = run(run_brief(fake, SETTINGS, raw))
    assert (result.error, result.count_ok, result.length_ok, result.figures) == (None, True, True, [])
    assert result.passed and result.requests == 2 and not result.fixed
    assert [c["kind"] for c in fake.calls] == ["outline", "script"]
    # The real prompts and limits were used.
    assert "exactly 3 slides" in fake.calls[0]["contents"][0]
    assert fake.calls[1]["max_output_tokens"] == 16384


def test_an_invented_figure_fails_the_brief():
    raw, n, budgets = plan("b04")
    fake = FakeGateway({"outline": [outline(n)], "script": [script(budgets, extra="73% of students say")]})
    result = run(run_brief(fake, SETTINGS, raw))
    assert result.figures == ["73%"] and not result.passed


def test_a_short_script_gets_the_length_fix_like_the_app():
    raw, n, budgets = plan("b01")
    short = [max(20, b // 2) for b in budgets]
    fix = {"slides": [{"position": i, "script": " ".join(["word"] * (b - 1)) + " end.",
                       "talking_points": ["one", "two", "three"]} for i, b in enumerate(budgets, 1)]}
    fake = FakeGateway({"outline": [outline(n)], "script": [script(short)], "script_fix": [fix]})
    result = run(run_brief(fake, SETTINGS, raw))
    assert result.fixed and result.length_ok and result.words_before_fix < result.words
    assert result.requests == 3
    # --no-fix keeps the first version.
    fake = FakeGateway({"outline": [outline(n)], "script": [script(short)]})
    result = run(run_brief(fake, SETTINGS, raw, fix=False))
    assert not result.fixed and not result.length_ok


def test_an_outline_one_slide_short_is_fitted_and_noted():
    raw, n, budgets = plan("b02")
    fake = FakeGateway({"outline": [outline(n - 1)], "script": [script(budgets)]})
    result = run(run_brief(fake, SETTINGS, raw))
    assert result.outline_slides == n - 1 and result.count_ok
    assert f"Gemini gave {n - 1}, fitted" in render_report([result], model="m", started="now")


def test_an_ai_error_is_reported_and_the_run_goes_on():
    raw4, n4, budgets4 = plan("b04")
    fake = FakeGateway({"outline": [AIError("ai_busy", requests=1), outline(n4)], "script": [script(budgets4)]})
    results = run(run_all(fake, SETTINGS, [BRIEFS["b02"], raw4], progress=lambda _: None))
    assert results[0].error == "ai_busy" and results[0].requests == 1 and not results[0].passed
    assert results[1].passed
    report = render_report(results, model="gemini-test", started="2026-12-05 10:00")
    assert "automatic checks passed: 1 of 2" in report
    assert "error: `ai_busy`" in report and "## b04:" in report and "Full scripts" in report


def test_the_command_refuses_fake_mode_and_a_missing_key(monkeypatch, capsys):
    from tests.prompt_eval import __main__ as cli

    monkeypatch.setattr(cli, "get_settings", lambda: Settings(supabase_url="https://x.supabase.co", gemini_fake=True))
    assert cli.main([]) == 2
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(supabase_url="https://x.supabase.co", gemini_api_key=""))
    assert cli.main([]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().out
    assert prompt_eval.BRIEFS.exists()
