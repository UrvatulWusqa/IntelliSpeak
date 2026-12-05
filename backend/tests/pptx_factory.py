"""Builds the import test files in memory (spec 10.2, Import row).

Generating them keeps binary fixtures out of the repository and makes each
case's content obvious from the test that uses it.
"""

from __future__ import annotations

import io
import zipfile

from pptx import Presentation
from pptx.util import Inches, Pt

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

TITLE_AND_CONTENT = 1
TITLE_ONLY = 5
BLANK = 6


def _save(prs) -> bytes:
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def new_deck():
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    return prs


def add_text_slide(prs, title: str, lines: list[str], notes: str | None = None, hidden: bool = False):
    slide = prs.slides.add_slide(prs.slide_layouts[TITLE_AND_CONTENT])
    slide.shapes.title.text = title
    body = slide.placeholders[1].text_frame
    body.text = lines[0] if lines else ""
    for line in lines[1:]:
        body.add_paragraph().text = line
    if notes is not None:
        slide.notes_slide.notes_text_frame.text = notes
    if hidden:
        slide._element.set("show", "0")
    return slide


def simple_deck(n: int = 3, *, notes_every: int = 1, hidden: tuple[int, ...] = ()) -> bytes:
    """``n`` title-and-content slides; notes on every ``notes_every``-th slide."""
    prs = new_deck()
    for i in range(1, n + 1):
        add_text_slide(prs, f"Slide {i}", [f"Point {i}a", f"Point {i}b"],
                       notes=f"Say this on slide {i}." if notes_every and i % notes_every == 0 else None,
                       hidden=i in hidden)
    return _save(prs)


def rich_deck() -> bytes:
    """Notes, a table, grouped shapes, a slide without a title placeholder, and
    text placed out of order on the page (reading order is top, then left)."""
    prs = new_deck()

    add_text_slide(prs, "Why sleep matters", ["Teens need 8 to 10 hours", "  Most get   less  "],
                   notes="Open with the question.\n\nThen the numbers.")

    slide = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    slide.shapes.title.text = "Survey results"
    table = slide.shapes.add_table(3, 2, Inches(1), Inches(2), Inches(6), Inches(2)).table
    for r, (a, b) in enumerate([("Group", "Hours"), ("Year 9", "7.1"), ("Year 12", "")]):
        table.cell(r, 0).text, table.cell(r, 1).text = a, b
    # Below the table on the page, but added before the caption above it.
    slide.shapes.add_textbox(Inches(1), Inches(5), Inches(6), Inches(1)).text_frame.text = "Source: class survey"
    slide.shapes.add_textbox(Inches(1), Inches(1.4), Inches(6), Inches(0.5)).text_frame.text = "Hours slept a night"

    slide = prs.slides.add_slide(prs.slide_layouts[BLANK])
    group = slide.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(6), Inches(3), Inches(3), Inches(1)).text_frame.text = "Right box"
    group.shapes.add_textbox(Inches(1), Inches(3), Inches(3), Inches(1)).text_frame.text = "Left box"
    top = slide.shapes.add_textbox(Inches(1), Inches(0.5), Inches(8), Inches(1)).text_frame
    top.text = "What we can change"
    top.paragraphs[0].runs[0].font.size = Pt(40)

    slide = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    slide.shapes.title.text = "Questions?"
    return _save(prs)


def deck_with_slides(n: int) -> bytes:
    prs = new_deck()
    for i in range(n):
        slide = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
        slide.shapes.title.text = f"Slide {i + 1}"
    return _save(prs)


def textless_deck() -> bytes:
    prs = new_deck()
    for _ in range(3):
        prs.slides.add_slide(prs.slide_layouts[BLANK])
    return _save(prs)


def encrypted_pptx() -> bytes:
    """What a password-protected .pptx starts with: an OLE container, not a ZIP."""
    return OLE_MAGIC + b"\x00" * 504 + b"EncryptedPackage"


def legacy_ppt() -> bytes:
    return OLE_MAGIC + b"\x00" * 504 + b"PowerPoint Document"


def _rewrite(data: bytes, *, drop: str | None = None, replace: dict[str, bytes] | None = None,
             add: dict[str, bytes] | None = None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            if item.filename == drop:
                continue
            body = (replace or {}).get(item.filename, src.read(item.filename))
            dst.writestr(item.filename, body)
        for name, body in (add or {}).items():
            dst.writestr(name, body)
    return out.getvalue()


def without_presentation_xml() -> bytes:
    return _rewrite(simple_deck(2), drop="ppt/presentation.xml")


def zip_bomb() -> bytes:
    """A valid deck plus one 20 MB entry of zeros that compresses about 1,000 to 1."""
    return _rewrite(simple_deck(2), add={"ppt/media/padding.bin": b"\x00" * (20 * 1024 * 1024)})


def too_many_entries() -> bytes:
    return _rewrite(simple_deck(1), add={f"customXml/item{i}.xml": b"<a/>" for i in range(5001)})


def external_entity_deck(secret_path: str) -> bytes:
    """Slide 1's XML declares an external entity pointing at a local file and uses it as text."""
    data = simple_deck(1)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml = zf.read("ppt/slides/slide1.xml").decode("utf-8")
    uri = "file:///" + secret_path.replace("\\", "/").lstrip("/")
    doctype = f'<!DOCTYPE p:sld [<!ENTITY xxe SYSTEM "{uri}">]>'
    xml = xml.replace("?>", "?>" + doctype, 1).replace(">Slide 1<", ">&xxe;<", 1)
    return _rewrite(data, replace={"ppt/slides/slide1.xml": xml.encode("utf-8")})


# -- Layout-aware extraction (spec 6.7) ------------------------------------------------

def _png() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (40, 90, 160)).save(out, "PNG")
    return out.getvalue()


def _text(shapes, x, y, w, h, text, pt=None):
    box = shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = box.text_frame
    lines = text.split("\n")
    frame.text = lines[0]
    for line in lines[1:]:
        frame.add_paragraph().text = line
    if pt:
        for paragraph in frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(pt)
    return box


def _card(shapes, x, y, w, h, kind=None):
    from pptx.enum.shapes import MSO_SHAPE
    return shapes.add_shape(kind or MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))


CARDS = [
    ("01", "Listen", "English voice + optional camera"),
    ("02", "Understand", "Text, vocal and facial cues"),
    ("03", "Context", "Weighted fusion + Dual-RAG"),
    ("04", "Respond", "Guarded English reply + avatar"),
    ("05", "Continue", "Insights, wellness, therapist"),
]
BENEFIT = "EXPECTED BENEFIT · More context-aware support, usable self-care tools, and a bridge to professional help."


def add_card_slide(prs):
    """The FYP deck's "Proposed solution" slide: a background, a decorative picture,
    a header bar with a kicker and the title, five cards of number + heading + text
    (added right to left, so shape order is not reading order), a benefit box and a
    "03 / 16" page number in its own small box."""
    from pptx.enum.shapes import MSO_SHAPE
    slide = prs.slides.add_slide(prs.slide_layouts[BLANK])
    shapes = slide.shapes
    _card(shapes, 0, 0, 13.333, 7.5, MSO_SHAPE.RECTANGLE)                       # background
    shapes.add_picture(io.BytesIO(_png()), Inches(-1.5), Inches(-1), Inches(7), Inches(7))   # decoration
    _card(shapes, 0.48, 0.25, 12.38, 1.13)                                     # header bar
    _text(shapes, 0.72, 0.39, 11, 0.25, "03 · PROPOSED SOLUTION & EFFECTIVENESS", 11)
    _text(shapes, 0.72, 0.74, 11.9, 0.56, "One support journey — with safety and consent throughout", 24)
    _card(shapes, 11.5, 7.02, 0.85, 0.27)
    _text(shapes, 11.7, 7.03, 0.9, 0.24, "03 / 16", 9)
    for i in reversed(range(len(CARDS))):
        number, heading, description = CARDS[i]
        x = 0.75 + 2.55 * i
        _card(shapes, x, 2.1, 2.35, 3.35)
        _text(shapes, x + 0.15, 2.36, 1.0, 0.5, number, 30)
        _text(shapes, x + 0.15, 3.08, 2.1, 0.45, heading, 19)
        _text(shapes, x + 0.15, 3.67, 2.05, 1.1, description, 16)
    _card(shapes, 0.83, 5.75, 11.7, 0.79)
    _text(shapes, 1.02, 5.96, 11.2, 0.45, BENEFIT, 16)
    slide.notes_slide.notes_text_frame.text = "Walk through the journey left to right."
    return slide


def add_group_slide(prs):
    """Two group shapes side by side (the right one added first) and a small footer."""
    slide = prs.slides.add_slide(prs.slide_layouts[BLANK])
    _text(slide.shapes, 0.8, 0.5, 11, 0.8, "How the signals combine", 32)
    for x, heading, description in [(7.0, "Face", "Blendshapes run on the phone."),
                                    (1.0, "Voice", "Speech is turned into text.")]:
        group = slide.shapes.add_group_shape()
        _text(group.shapes, x, 2.0, 4.5, 0.5, heading, 20)
        _text(group.shapes, x, 2.6, 4.5, 1.0, description, 16)
    _text(slide.shapes, 0.5, 7.05, 6, 0.3, "Empath-OS · SRS Presentation", 9)
    return slide


def add_placeholder_slide(prs):
    """A real title placeholder, a body placeholder of bullets, and bigger text lower down."""
    slide = add_text_slide(prs, "Why sleep matters", ["Teens need 8 to 10 hours", "Most get less"])
    _text(slide.shapes, 6.5, 2.2, 3, 1.2, "8 to 10 hours", 60)
    return slide


def add_loose_slide(prs):
    """No cards: two columns of heading + text boxes, added interleaved, and a lone page number."""
    slide = prs.slides.add_slide(prs.slide_layouts[BLANK])
    _text(slide.shapes, 0.8, 0.5, 11, 0.8, "Before and after the study", 36)
    _text(slide.shapes, 1.0, 2.0, 5, 0.5, "Before", 20)
    _text(slide.shapes, 7.0, 2.0, 5, 0.5, "After", 20)
    _text(slide.shapes, 1.0, 2.6, 5, 1.0, "Students slept 6 hours.", 16)
    _text(slide.shapes, 7.0, 2.6, 5, 1.0, "They slept 7.5 hours.", 16)
    _text(slide.shapes, 12.4, 7.0, 0.5, 0.3, "5", 10)
    return slide


def add_picture_slide(prs):
    """A diagram picture placed after the title: content, so the slide needs its image."""
    slide = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    slide.shapes.title.text = "Context diagram"
    slide.shapes.add_picture(io.BytesIO(_png()), Inches(2), Inches(1.6), Inches(8), Inches(5))
    return slide


def add_chart_slide(prs):
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    slide = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    slide.shapes.title.text = "Hours slept by year group"
    data = CategoryChartData()
    data.categories = ["Year 9", "Year 12"]
    data.add_series("Hours", (7.1, 6.4))
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1.6), Inches(8), Inches(5), data)
    return slide


def layout_deck() -> bytes:
    """Slides 1 to 6: cards, groups, a title placeholder, loose columns, a picture, a chart."""
    prs = new_deck()
    for add in (add_card_slide, add_group_slide, add_placeholder_slide, add_loose_slide, add_picture_slide,
                add_chart_slide):
        add(prs)
    return _save(prs)
