"""PowerPoint export (spec 6.8, FR2.3.7, FR2.9.5).

* AI decks are drawn from scratch on blank 16:9 slides from the same layout
  engine as the editor preview (``slide_design.compose``), converting 1 grid
  unit to 7,620 EMU, so every box lands where the preview shows it. Font sizes
  come from the shared fitting rule, not PowerPoint's auto-fit.
* Imported decks are the user's original file with each slide's script written
  into its speaker notes; nothing else is touched.

Everything is built in memory; nothing is stored.
"""

from __future__ import annotations

import re
from io import BytesIO
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from app.services.content.slide_design import compose, deck_contexts
from app.services.content.slide_fit import design

EMU_PER_UNIT = 7620  # 1/120 inch
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
BLANK_LAYOUT = 6

ANCHOR = {"top": MSO_ANCHOR.TOP, "middle": MSO_ANCHOR.MIDDLE, "bottom": MSO_ANCHOR.BOTTOM}
ALIGN = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER}


def emu(units: float) -> Emu:
    return Emu(round(units * EMU_PER_UNIT))


def rgb(hex_colour: str) -> RGBColor:
    return RGBColor.from_string(hex_colour.lstrip("#").upper())


def filename(title: str) -> str:
    """The title in lower case, non-alphanumerics as hyphens, at most 60 characters."""
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:60].strip("-")
    return f"{slug or 'presentation'}.pptx"


def _plain(shape) -> None:
    """No theme style (python-pptx adds one with an outline and effects), no outline."""
    style = shape._element.find(qn("p:style"))
    if style is not None:
        shape._element.remove(style)
    shape.line.fill.background()


def _draw_shape(slide, el: dict) -> None:
    kind = MSO_SHAPE.OVAL if el["type"] == "oval" else (
        MSO_SHAPE.ROUNDED_RECTANGLE if el.get("radius") else MSO_SHAPE.RECTANGLE)
    shape = slide.shapes.add_shape(kind, emu(el["x"]), emu(el["y"]), emu(el["w"]), emu(el["h"]))
    _plain(shape)
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(el["fill"])
    if kind == MSO_SHAPE.ROUNDED_RECTANGLE:
        shape.adjustments[0] = min(0.5, el["radius"] / min(el["w"], el["h"]))


def _draw_text(slide, el: dict, font: str, line_height: float) -> None:
    box = slide.shapes.add_textbox(emu(el["x"]), emu(el["y"]), emu(el["w"]), emu(el["h"]))
    box.name = el["role"]
    frame = box.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.vertical_anchor = ANCHOR[el["valign"]]
    for i, line in enumerate(el["text"].split("\n")):
        paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        paragraph.alignment = ALIGN[el["align"]]
        paragraph.line_spacing = line_height
        run = paragraph.add_run()
        run.text = line
        run.font.name = font
        run.font.size = Pt(el["size"])
        run.font.bold = el["weight"] >= 700
        run.font.color.rgb = rgb(el["color"])


def _set_notes(slide, script: str) -> None:
    slide.notes_slide.notes_text_frame.text = script


def build_ai_deck(deck: dict[str, Any], slides: list[dict[str, Any]]) -> bytes:
    """A themed 16:9 deck: one slide per row, in its layout, script in the notes."""
    spec = design()
    prs = Presentation()
    prs.slide_width = emu(spec["grid"]["width"])
    prs.slide_height = emu(spec["grid"]["height"])
    blank = prs.slide_layouts[BLANK_LAYOUT]
    for row, ctx in zip(slides, deck_contexts(slides, deck)):
        drawn = compose(deck.get("theme") or "indigo", row.get("layout") or "points", row, ctx)
        slide = prs.slides.add_slide(blank)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = rgb(drawn["background"])
        for el in drawn["elements"]:
            if el["type"] == "text":
                _draw_text(slide, el, spec["font"], spec["lineHeight"])
            else:
                _draw_shape(slide, el)
        _set_notes(slide, row.get("script") or "")
    out = BytesIO()
    prs.save(out)
    return out.getvalue()


def build_import_deck(original: bytes, slides: list[dict[str, Any]]) -> bytes:
    """The original file with scripts in the notes, matched by position. A slide
    with no script keeps its own notes."""
    prs = Presentation(BytesIO(original))
    by_position = {row["position"]: row for row in slides}
    for position, slide in enumerate(prs.slides, start=1):
        script = (by_position.get(position) or {}).get("script") or ""
        if script.strip():
            _set_notes(slide, script)
    out = BytesIO()
    prs.save(out)
    return out.getvalue()
