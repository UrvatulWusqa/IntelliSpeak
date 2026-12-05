"""PowerPoint export (spec 6.8): build, then read back with python-pptx."""

import json
from io import BytesIO
from pathlib import Path

import pytest
from pptx import Presentation

from app.services.content.pptx_export import EMU_PER_UNIT, build_ai_deck, build_import_deck, filename
from app.services.content.slide_design import compose, deck_contexts

RECORDED = json.loads((Path(__file__).parent / "fixtures" / "gemini" / "script.json").read_text("utf-8"))["reply"]["slides"]
OUTLINE = json.loads((Path(__file__).parent / "fixtures" / "gemini" / "outline.json").read_text("utf-8"))["reply"]["slides"]
DECK = {"title": "Social media and sleep", "theme": "ocean", "audience": "Classmates", "duration_min": 8}


def slides():
    return [{"position": s["position"], "title": OUTLINE[i]["title"], "bullets": s["bullets"], "script": s["script"],
             "layout": s["layout"], "layout_data": s["layout_data"]} for i, s in enumerate(RECORDED)]


@pytest.fixture(scope="module")
def built():
    rows = slides()
    return rows, Presentation(BytesIO(build_ai_deck(DECK, rows)))


def texts(slide):
    return [s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text]


def test_one_16_by_9_slide_per_row_with_the_script_in_the_notes(built):
    rows, prs = built
    assert (prs.slide_width, prs.slide_height) == (12192000, 6858000)  # 13.333 x 7.5 inches
    assert len(prs.slides) == 9
    for row, slide in zip(rows, prs.slides):
        assert slide.notes_slide.notes_text_frame.text == row["script"]


def test_titles_and_bullets_are_on_the_slides(built):
    rows, prs = built
    first, points, closing = prs.slides[0], prs.slides[1], prs.slides[8]
    assert rows[0]["title"] in texts(first) and "Classmates · 8 min" in texts(first)
    assert all(b in texts(points) for b in rows[1]["bullets"])
    assert "Pick one habit and try it for seven days" in texts(closing)


def test_backgrounds_and_text_colours_follow_the_theme(built):
    _, prs = built
    assert str(prs.slides[0].background.fill.fore_color.rgb) == "083344"   # Ocean dark
    assert str(prs.slides[4].background.fill.fore_color.rgb) == "0E7490"   # statement: primary
    title = next(s for s in prs.slides[0].shapes if s.name == "title")
    run = title.text_frame.paragraphs[0].runs[0]
    assert str(run.font.color.rgb) == "FFFFFF" and run.font.bold and run.font.name == "Inter"


def test_every_box_is_where_the_preview_draws_it(built):
    rows, prs = built
    for row, ctx, slide in zip(rows, deck_contexts(rows, DECK), prs.slides):
        expected = compose("ocean", row["layout"], row, ctx)["elements"]
        assert len(slide.shapes) == len(expected)
        for el, shape in zip(expected, slide.shapes):
            assert (shape.left, shape.top, shape.width, shape.height) == tuple(
                round(el[k] * EMU_PER_UNIT) for k in ("x", "y", "w", "h"))
            if el["type"] == "text":
                assert shape.text_frame.paragraphs[0].runs[0].font.size.pt == el["size"]


def test_shapes_have_no_outline_or_theme_style(built):
    _, prs = built
    bar = next(s for s in prs.slides[1].shapes if not s.has_text_frame or not s.text_frame.text)
    assert bar._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}style") is None


def test_a_slide_without_a_layout_is_drawn_as_points():
    prs = Presentation(BytesIO(build_ai_deck(DECK, [{"position": 1, "title": "Plain", "bullets": ["A"], "script": ""}])))
    assert "Plain" in texts(prs.slides[0]) and "A" in texts(prs.slides[0])


def test_filename_slug():
    assert filename("Social media & student mental health!") == "social-media-student-mental-health.pptx"
    assert filename("x" * 80) == "x" * 60 + ".pptx"
    assert filename("   ") == "presentation.pptx"
    assert filename("Ünïcode only ✓") == "n-code-only.pptx"


def test_an_imported_deck_keeps_its_design_and_gets_the_scripts():
    original = Presentation()
    for i in range(3):
        s = original.slides.add_slide(original.slide_layouts[1])
        s.shapes.title.text = f"Imported {i + 1}"
    original.slides[1].notes_slide.notes_text_frame.text = "My own notes"
    original.slides[2].notes_slide.notes_text_frame.text = "Keep these"
    buf = BytesIO()
    original.save(buf)

    rows = [{"position": 1, "script": "Script one"}, {"position": 2, "script": "Script two"}, {"position": 3, "script": ""}]
    out = Presentation(BytesIO(build_import_deck(buf.getvalue(), rows)))
    assert [s.shapes.title.text for s in out.slides] == ["Imported 1", "Imported 2", "Imported 3"]
    assert [s.notes_slide.notes_text_frame.text for s in out.slides] == ["Script one", "Script two", "Keep these"]
    assert [len(s.shapes) for s in out.slides] == [len(s.shapes) for s in original.slides]
