"""Timing maths (spec 6.1), on the cases shared with frontend/src/lib/timing.test.js."""

import json
from pathlib import Path

import pytest

from app.services.content import timing

CASES = json.loads((Path(__file__).resolve().parents[2] / "shared" / "timing-cases.json").read_text(encoding="utf-8"))
WPM = CASES["wpm"]


@pytest.mark.parametrize("case", CASES["word_count"], ids=lambda c: repr(c["text"]))
def test_word_count(case):
    assert timing.word_count(case["text"]) == case["words"]


def test_word_count_of_none():
    assert timing.word_count(None) == 0


@pytest.mark.parametrize("case", CASES["target_words"], ids=lambda c: str(c["minutes"]))
def test_target_words(case):
    assert timing.target_words(case["minutes"], WPM) == case["words"]


@pytest.mark.parametrize("case", CASES["suggested_minutes"], ids=lambda c: str(c["slides"]))
def test_suggested_minutes(case):
    assert timing.suggested_minutes(case["slides"]) == case["minutes"]


@pytest.mark.parametrize("case", CASES["slide_count"], ids=lambda c: str(c["minutes"]))
def test_slide_count(case):
    assert timing.slide_count(case["minutes"]) == case["slides"]


@pytest.mark.parametrize("case", CASES["slide_budgets"], ids=lambda c: f"{c['target']}/{c['slides']}")
def test_slide_budgets(case):
    budgets = timing.slide_budgets(case["target"], case["slides"])
    assert budgets == case["budgets"]
    assert sum(budgets) == case["target"]


@pytest.mark.parametrize("case", CASES["est_seconds"], ids=lambda c: str(c["words"]))
def test_est_seconds(case):
    assert timing.est_seconds(case["words"], WPM) == case["seconds"]


@pytest.mark.parametrize("case", CASES["deck_time"], ids=lambda c: str(c["seconds"]))
def test_format_deck_time(case):
    assert timing.format_deck_time(case["seconds"]) == case["text"]


@pytest.mark.parametrize("case", CASES["slide_time"], ids=lambda c: str(c["seconds"]))
def test_format_slide_time(case):
    assert timing.format_slide_time(case["seconds"]) == case["text"]


def test_budgets_add_up_for_every_length():
    for minutes in range(2, 31):
        n = timing.slide_count(minutes)
        budgets = timing.slide_budgets(timing.target_words(minutes), n)
        assert len(budgets) == n
        assert sum(budgets) == timing.target_words(minutes)
        # Opening and closing slides get less than the middle ones.
        assert budgets[0] < budgets[1] and budgets[-1] < budgets[-2]
