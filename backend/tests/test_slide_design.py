"""Slide design (spec 6.13): text fitting, layout composition and theme contrast.

The fit and compose cases are shared with frontend/src/lib/slideDesign.test.js,
so the preview and the export agree.
"""

import json

import pytest

from app.services.content.slide_design import compose, deck_contexts
from app.services.content.slide_fit import DESIGN_DIR, count_lines, design, fit_size, themes

FIT = json.loads((DESIGN_DIR / "fit-cases.json").read_text("utf-8"))
COMPOSE = json.loads((DESIGN_DIR / "compose-cases.json").read_text("utf-8"))["cases"]


@pytest.mark.parametrize("case", FIT["fit"], ids=lambda c: f"{c['layout']}-{c['field']}")
def test_fit_size_matches_the_shared_cases(case):
    size, overflow = fit_size(case["layout"], case["field"], case["content"])
    assert {"size": size, "overflow": overflow} == case["expected"]


@pytest.mark.parametrize("case", FIT["lines"])
def test_count_lines_matches_the_shared_cases(case):
    assert count_lines(case["text"], case["width"], case["size"], case["weight"]) == case["expected"]


@pytest.mark.parametrize("case", COMPOSE, ids=lambda c: f"{c['theme']}-{c['layout']}")
def test_compose_matches_the_shared_cases(case):
    assert compose(case["theme"], case["layout"], case["slide"], case["ctx"]) == case["expected"]


# -- Contrast (FR2.9.7) ---------------------------------------------------------

def _luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _pairs():
    """Every (layout, field, text colour, background) in the recipes."""
    for layout, recipe in design()["layouts"].items():
        for field, box in recipe.get("text", {}).items():
            if not box.get("decorative"):
                yield layout, field, box["color"], box["on"]
        for field, box in recipe.get("list", {}).items():
            yield layout, field, box["color"], box["on"]
            yield layout, f"{field}.marker", box["marker"]["color"], box["marker"]["on"]
        for field, box in recipe.get("pill", {}).items():
            yield layout, field, box["color"], box["on"]


def _hex(theme, token):
    return token if token.startswith("#") else theme[token]


@pytest.mark.parametrize("theme_key", themes()["order"])
def test_every_text_and_background_pair_reaches_4_5_to_1(theme_key):
    theme = themes()["themes"][theme_key]
    failures = [
        f"{layout}.{field}: {contrast(_hex(theme, fg), _hex(theme, bg)):.2f}"
        for layout, field, fg, bg in _pairs()
        if contrast(_hex(theme, fg), _hex(theme, bg)) < 4.5
    ]
    assert failures == []


def test_the_contrast_check_would_catch_a_bad_pair():
    assert contrast("#A5B4FC", "#4F46E5") < 4.5  # why the statement label is white
    assert round(contrast("#FFFFFF", "#000000"), 1) == 21.0


def test_every_background_is_the_one_its_text_sits_on():
    for layout, recipe in design()["layouts"].items():
        shapes = {s["fill"] for s in recipe.get("shapes", [])}
        for field, box in recipe.get("text", {}).items():
            assert box["on"] in shapes | {recipe["background"]}, f"{layout}.{field}"


# -- Composition details ---------------------------------------------------------

def test_empty_fields_draw_nothing_and_defaults_fill_in():
    out = compose("indigo", "closing", {"title": "Thanks", "bullets": ["Try one habit"]})
    texts = {e["role"]: e["text"] for e in out["elements"] if e["type"] == "text"}
    assert texts == {"title": "Thanks", "signOff": "Thank you · Questions?", "cta": "Try one habit"}
    out = compose("indigo", "title", {"title": "Talk"}, {})
    assert [e["role"] for e in out["elements"] if e["type"] == "text"] == ["title"]


def test_too_much_text_is_reported():
    long = "word " * 80
    out = compose("indigo", "points", {"title": long, "bullets": [long[:90]] * 5}, {"position": 2})
    assert out["overflow"] == ["title"]


def test_points_items_stack_without_overlapping():
    out = compose("indigo", "points", {"title": "T", "bullets": ["one " * 20, "two", "three"]}, {"position": 1})
    items = [e for e in out["elements"] if e.get("role") == "item"]
    for a, b in zip(items, items[1:]):
        assert b["y"] >= a["y"] + a["h"]
    assert items[-1]["y"] + items[-1]["h"] <= 330 + 520


def test_sections_are_numbered_in_order():
    slides = [{"layout": "title"}, {"layout": "section"}, {"layout": "points"}, {"layout": "section"}]
    assert [c["section_number"] for c in deck_contexts(slides, {})] == [1, 1, 1, 2]
    assert [c["position"] for c in deck_contexts(slides, {})] == [1, 2, 3, 4]
