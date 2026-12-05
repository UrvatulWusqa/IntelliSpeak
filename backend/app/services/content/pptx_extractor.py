"""Checks and text extraction for uploaded decks (spec 6.7, FR2.5.2, FR2.5.3).

Everything here is pure: bytes in, a verdict or the extracted text out. The
order of the checks matters, because cheap checks protect the expensive ones:
nothing is unzipped before the size and type are known, and python-pptx only
sees a ZIP that passed the safety limits.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Iterator

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.oxml.ns import qn
from pptx.shapes.picture import Picture

MAX_BYTES = 25 * 1024 * 1024
MAX_SLIDES = 60
MAX_ENTRIES = 5000
MAX_UNCOMPRESSED = 200 * 1024 * 1024
MAX_RATIO = 100
# The ratio check applies to entries over 1 MB: small XML parts (a slide of
# repeated bullets, an empty table) often compress far better than 100:1, and
# a bomb needs size to do harm. The 200 MB total covers everything else.
RATIO_FROM_BYTES = 1024 * 1024
REQUIRED_PARTS = ("[Content_Types].xml", "ppt/presentation.xml")

TITLE_MAX = 150
FIELD_MAX = 4000
PREVIEW_SLIDES = 3
PREVIEW_BODY = 120

ZIP_MAGIC = b"PK\x03\x04"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


@dataclass
class ImportRejected(Exception):
    """A check failed. ``code`` is from spec 5.3; ``extra`` goes into the error body."""
    code: str
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        super().__init__(self.code)


# -- Checks 3 to 6 ---------------------------------------------------------------

def extension(name: str) -> str | None:
    lower = name.lower().strip()
    if lower.endswith(".pptx"):
        return "pptx"
    if lower.endswith(".ppt"):
        return "ppt"
    return None


def sniff(data: bytes, name: str) -> str:
    """Check 3, magic bytes: "zip" to continue, or "ole" for an old .ppt that needs converting."""
    ext = extension(name)
    if ext is None:
        raise ImportRejected("file_type_invalid")
    if data.startswith(ZIP_MAGIC):
        return "zip"
    if data.startswith(OLE_MAGIC):
        # A password-protected .pptx is an OLE container holding the encrypted package.
        if ext == "pptx":
            raise ImportRejected("file_encrypted")
        return "ole"
    raise ImportRejected("file_type_invalid")


def check_zip(data: bytes) -> None:
    """Check 4, ZIP safety: entry count, total size, compression ratio, required parts."""
    try:
        with zipfile.ZipFile(BytesIO(data)) as zf:
            infos = zf.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, EOFError) as exc:
        raise ImportRejected("file_corrupt") from exc
    if len(infos) > MAX_ENTRIES:
        raise ImportRejected("file_corrupt")
    if sum(i.file_size for i in infos) > MAX_UNCOMPRESSED:
        raise ImportRejected("file_corrupt")
    for info in infos:
        if info.file_size > RATIO_FROM_BYTES and info.file_size > MAX_RATIO * max(info.compress_size, 1):
            raise ImportRejected("file_corrupt")
    names = {i.filename for i in infos}
    if any(part not in names for part in REQUIRED_PARTS):
        raise ImportRejected("file_corrupt")


def open_deck(data: bytes):
    """Checks 5 and 6: python-pptx can open it, and it has at most 60 slides."""
    try:
        prs = Presentation(BytesIO(data))
        count = len(prs.slides)
    except Exception as exc:  # noqa: BLE001 - any failure to parse means a damaged file
        raise ImportRejected("file_corrupt") from exc
    if count > MAX_SLIDES:
        raise ImportRejected("too_many_slides", {"slide_count": count})
    return prs


def check_pptx(data: bytes):
    """Checks 4 to 6 on .pptx bytes; returns the opened deck."""
    check_zip(data)
    return open_deck(data)


# -- Extraction ------------------------------------------------------------------
#
# Designed decks are mostly loose text boxes laid over cards, so reading every
# shape top-then-left reads a row of cards line by line and mixes their text.
# Instead, text is grouped into blocks first (a card, a group shape, or a column
# of stacked boxes), the blocks are put in reading order, and each block becomes
# one line (spec 6.7). Positions are in EMU, 914,400 to the inch.

EMU_PER_INCH = 914400
ROW_TOLERANCE = int(0.25 * EMU_PER_INCH)     # blocks whose tops are this close share a row
COLUMN_GAP = int(0.3 * EMU_PER_INCH)         # stacked loose boxes this close form one block
KICKER_GAP = EMU_PER_INCH                    # a kicker sits at most this far above the title
KICKER_OVERLAP = int(0.1 * EMU_PER_INCH)
TITLE_ZONE = 0.4             # without a title placeholder, the title is in the top 40%
BACKGROUND_SHARE = 0.8       # a box covering 80% of the slide is background, not a card
DECOR_SHARE = 0.25           # a picture behind the text this big, or off the edge, is decoration
FOOTER_ZONE = 0.93           # footers start in the bottom 7% of the slide
PAGE_NUMBER_ZONE = 0.9       # a lone number in the bottom 10% is a page number
FOOTER_MAX_PT = 12
FOOTER_MAX_HEIGHT = int(0.4 * EMU_PER_INCH)
DEFAULT_PT = 18.0            # text with no size set anywhere on the slide
HEADING_MAX_WORDS = 7
HEADING_MAX_CHARS = 60
KICKER_MAX_WORDS = 12
KICKER_SHORT_WORDS = 6
PREVIEW_BLOCKS = 8
PREVIEW_BLOCK_CHARS = 140
DEFAULT_SIZE = (12192000, 6858000)           # 13.333 x 7.5 inches

PAGE_NUMBER = re.compile(r"^(page|slide)?\s*\d{1,3}\s*(/|of)\s*\d{1,3}$", re.IGNORECASE)
LONE_NUMBER = re.compile(r"^\(?\d{1,3}[.)]?$")
SENTENCE_END = (".", "!", "?", ":", ";", ",")
DIAGRAM_URI = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
NOISE_PLACEHOLDERS = {PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.SLIDE_NUMBER, PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.HEADER}
TITLE_PLACEHOLDERS = {PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE, PP_PLACEHOLDER.VERTICAL_TITLE}
LIST_PLACEHOLDERS = {PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT, PP_PLACEHOLDER.VERTICAL_BODY,
                     PP_PLACEHOLDER.VERTICAL_OBJECT}
CONTAINER_TYPES = {MSO_SHAPE_TYPE.AUTO_SHAPE, MSO_SHAPE_TYPE.FREEFORM}


def clean(text: str | None) -> str:
    """Whitespace collapsed to single spaces (line breaks inside a paragraph included)."""
    return " ".join((text or "").split())


def cap(text: str, limit: int = FIELD_MAX) -> str:
    return text if len(text) <= limit else text[:limit].rstrip()


def words(text: str) -> int:
    return len(text.split())


@dataclass(frozen=True)
class Box:
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    @property
    def area(self) -> int:
        return max(self.width, 0) * max(self.height, 0)

    def holds(self, x: float, y: float) -> bool:
        return self.left <= x <= self.right and self.top <= y <= self.bottom

    def union(self, other: "Box") -> "Box":
        left, top = min(self.left, other.left), min(self.top, other.top)
        return Box(left, top, max(self.right, other.right) - left, max(self.bottom, other.bottom) - top)


@dataclass(eq=False)
class _Text:
    """One shape's text (or a table's rows) with where it sits on the slide."""
    box: Box
    paragraphs: list[str]
    size: float | None = None       # largest font size in points, if any is set
    group: int | None = None        # the top-level group shape it is inside
    table: bool = False
    listing: bool = False           # a bulleted list: each paragraph is its own block
    title_placeholder: bool = False
    seq: int = 0

    @property
    def text(self) -> str:
        return _join_paragraphs(self.paragraphs)

    @property
    def centre(self) -> tuple[float, float]:
        return self.box.left + self.box.width / 2, self.box.top + self.box.height / 2


@dataclass
class _Block:
    box: Box
    seq: tuple[int, int]
    pieces: list[_Text] = field(default_factory=list)
    line: str | None = None         # already one line: a table row or a list item


@dataclass
class _Parts:
    texts: list[_Text]
    containers: list[Box]
    groups: dict[int, Box]
    visual: bool


Transform = tuple[float, float, float, float]    # x' = x * sx + dx, y' = y * sy + dy
IDENTITY: Transform = (1.0, 1.0, 0.0, 0.0)


def _join_paragraphs(paragraphs: list[str]) -> str:
    """Paragraphs of one shape: a space when the first ends a sentence or the next
    carries on in lower case ("Companion" + "using ML"), otherwise " · " (two names)."""
    out = paragraphs[0] if paragraphs else ""
    for paragraph in paragraphs[1:]:
        out += (" " if out.endswith(SENTENCE_END) or paragraph[:1].islower() else " · ") + paragraph
    return out


def _shape_type(shape):
    try:
        return shape.shape_type
    except (NotImplementedError, AttributeError, KeyError, ValueError):
        return None


def _placeholder_type(shape):
    if not getattr(shape, "is_placeholder", False):
        return None
    try:
        return shape.placeholder_format.type
    except (AttributeError, KeyError, ValueError):
        return None


def _group_transform(group, outer: Transform) -> Transform:
    """Maps a group's child coordinates onto the slide (groups can be moved and scaled)."""
    xfrm = group._element.find(f"{qn('p:grpSpPr')}/{qn('a:xfrm')}")
    if xfrm is None:
        return outer
    parts = [xfrm.find(qn(f"a:{tag}")) for tag in ("off", "ext", "chOff", "chExt")]
    if any(part is None for part in parts):
        return outer
    off, ext, ch_off, ch_ext = parts
    try:
        cx, cy = int(ch_ext.get("cx")), int(ch_ext.get("cy"))
        sx = int(ext.get("cx")) / cx if cx else 1.0
        sy = int(ext.get("cy")) / cy if cy else 1.0
        dx = int(off.get("x")) - int(ch_off.get("x")) * sx
        dy = int(off.get("y")) - int(ch_off.get("y")) * sy
    except (TypeError, ValueError):
        return outer
    osx, osy, odx, ody = outer
    return (sx * osx, sy * osy, dx * osx + odx, dy * osy + ody)


def _box(shape, tf: Transform = IDENTITY) -> Box:
    try:
        left, top, width, height = (int(v or 0) for v in (shape.left, shape.top, shape.width, shape.height))
    except (AttributeError, KeyError, ValueError, TypeError):
        left = top = width = height = 0
    sx, sy, dx, dy = tf
    return Box(int(left * sx + dx), int(top * sy + dy), int(width * sx), int(height * sy))


def _font_pt(shape) -> float | None:
    """The largest font size set on the shape's text: on runs, paragraph defaults or its list style."""
    sizes = shape._element.xpath(
        ".//a:p/a:r/a:rPr/@sz | .//a:p/a:fld/a:rPr/@sz | .//a:p/a:pPr/a:defRPr/@sz"
        " | .//a:lstStyle/a:lvl1pPr/a:defRPr/@sz"
    )
    values = [int(v) for v in sizes if str(v).isdigit()]
    return max(values) / 100 if values else None


def _has_bullets(shape) -> bool:
    return bool(shape._element.xpath(".//a:p/a:pPr/a:buChar | .//a:p/a:pPr/a:buAutoNum"))


def _is_chart_or_diagram(shape) -> bool:
    if getattr(shape, "has_chart", False) and shape.has_chart:
        return True
    return bool(shape._element.xpath(f'.//a:graphicData[@uri="{DIAGRAM_URI}"]'))


def _table_rows(shape) -> list[str]:
    rows = []
    for row in shape.table.rows:
        cells = [clean(cell.text) for cell in row.cells]
        if any(cells):
            rows.append(" | ".join(cells).strip())
    return rows


def _leaves(shapes, tf: Transform) -> Iterator[tuple[Any, Transform]]:
    for shape in shapes:
        if _shape_type(shape) == MSO_SHAPE_TYPE.GROUP:
            yield from _leaves(shape.shapes, _group_transform(shape, tf))
        else:
            yield shape, tf


def _collect(slide, width: int, height: int) -> _Parts:
    """Every text shape, table, card-like box and picture on the slide, in slide coordinates."""
    texts: list[_Text] = []
    containers: list[Box] = []
    groups: dict[int, Box] = {}
    pictures: list[tuple[int, Box]] = []
    charted = False
    first_text: int | None = None
    slide_area = max(width * height, 1)

    for order, top_shape in enumerate(slide.shapes):
        grouped = _shape_type(top_shape) == MSO_SHAPE_TYPE.GROUP
        if grouped:
            groups[order] = _box(top_shape)
            leaves = list(_leaves(top_shape.shapes, _group_transform(top_shape, IDENTITY)))
        else:
            leaves = [(top_shape, IDENTITY)]
        for shape, tf in leaves:
            kind = _placeholder_type(shape)
            if kind in NOISE_PLACEHOLDERS:
                continue
            box = _box(shape, tf)
            group = order if grouped else None
            if isinstance(shape, Picture):
                pictures.append((order, box))
                continue
            if _is_chart_or_diagram(shape):
                charted = True
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = _table_rows(shape)
                if rows:
                    texts.append(_Text(box, rows, group=group, table=True, seq=len(texts)))
                    first_text = order if first_text is None else first_text
                continue
            paragraphs: list[str] = []
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                paragraphs = [line for line in (clean(p.text) for p in shape.text_frame.paragraphs) if line]
            if paragraphs:
                texts.append(_Text(
                    box, paragraphs, size=_font_pt(shape), group=group,
                    listing=len(paragraphs) > 1 and (kind in LIST_PLACEHOLDERS or _has_bullets(shape)),
                    title_placeholder=kind in TITLE_PLACEHOLDERS, seq=len(texts),
                ))
                first_text = order if first_text is None else first_text
            elif (not grouped and kind is None and _shape_type(shape) in CONTAINER_TYPES
                  and 0 < box.area < BACKGROUND_SHARE * slide_area):
                containers.append(box)

    def decoration(order: int, box: Box) -> bool:
        behind = first_text is not None and order < first_text
        off_edge = box.left < 0 or box.top < 0 or box.right > width or box.bottom > height
        return behind and (box.area >= DECOR_SHARE * slide_area or off_edge)

    visual = charted or any(not decoration(order, box) for order, box in pictures)
    return _Parts(texts, containers, groups, visual)


def _is_noise(t: _Text, height: int) -> bool:
    """Page numbers ("03 / 16", or a lone number at the bottom) and small footer text."""
    if t.table:
        return False
    text = t.text
    if PAGE_NUMBER.match(text):
        return True
    if LONE_NUMBER.match(text) and t.box.top >= PAGE_NUMBER_ZONE * height:
        return True
    if t.box.top >= FOOTER_ZONE * height and words(text) <= KICKER_MAX_WORDS:
        return t.size <= FOOTER_MAX_PT if t.size is not None else t.box.height <= FOOTER_MAX_HEIGHT
    return False


def _pick_title(texts: list[_Text], height: int) -> _Text | None:
    """The title placeholder, else the largest text in the top 40% of the slide. A number or
    statistic ("01", "≥ 99%": under 3 letters) is never the title."""
    for t in texts:
        if t.title_placeholder:
            return t
    zone = [t for t in texts
            if not t.table and not t.listing and t.box.top < TITLE_ZONE * height and _letters(t.text) >= 3]
    if not zone:
        return None
    return max(zone, key=lambda t: (t.size or DEFAULT_PT, -t.box.top))


def _pick_kicker(texts: list[_Text], title: _Text) -> _Text | None:
    """A short label just above the title: all caps, with "·" or "|", or under 6 words in a smaller font."""
    title_pt = title.size or DEFAULT_PT
    best = None
    for t in texts:
        if t is title or t.table or t.listing:
            continue
        text = t.text
        if LONE_NUMBER.match(text) or words(text) > KICKER_MAX_WORDS:
            continue
        if t.box.top >= title.box.top or t.box.bottom > title.box.top + KICKER_OVERLAP:
            continue
        if title.box.top - t.box.bottom > KICKER_GAP:
            continue
        if min(t.box.right, title.box.right) <= max(t.box.left, title.box.left):
            continue
        size = t.size or DEFAULT_PT
        if size > title_pt:
            continue
        capitals = any(c.isalpha() for c in text) and text == text.upper()
        label = capitals or "·" in text or "|" in text or (words(text) < KICKER_SHORT_WORDS and size < title_pt)
        if label and (best is None or t.box.bottom > best.box.bottom):
            best = t
    return best


def _container_of(t: _Text, containers: list[Box]) -> int | None:
    """The smallest card-like box holding the text's centre (and not much smaller than the text)."""
    x, y = t.centre
    fits = [i for i, c in enumerate(containers) if c.holds(x, y) and c.area * 2 >= t.box.area]
    return min(fits, key=lambda i: containers[i].area) if fits else None


def _columns(items: list[_Text]) -> list[list[_Text]]:
    """Loose boxes stacked in a column (overlapping by half the narrower width, at most
    0.3 inch apart) become one block; boxes side by side stay apart."""
    parent = list(range(len(items)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(items):
        for j in range(i + 1, len(items)):
            b = items[j]
            overlap = min(a.box.right, b.box.right) - max(a.box.left, b.box.left)
            if overlap <= 0 or overlap < 0.5 * min(a.box.width, b.box.width):
                continue
            if max(b.box.top - a.box.bottom, a.box.top - b.box.bottom) <= COLUMN_GAP:
                parent[root(i)] = root(j)
    clusters: dict[int, list[_Text]] = {}
    for i, t in enumerate(items):
        clusters.setdefault(root(i), []).append(t)
    return list(clusters.values())


def _in_rows(items: list, box_of, seq_of) -> list:
    """Top to bottom; items whose tops are within 0.25 inch form a row, read left to right."""
    rows: list[list] = []
    for item in sorted(items, key=lambda it: (box_of(it).top, seq_of(it))):
        if rows and box_of(item).top - box_of(rows[-1][0]).top <= ROW_TOLERANCE:
            rows[-1].append(item)
        else:
            rows.append([item])
    return [item for row in rows for item in sorted(row, key=lambda it: box_of(it).left)]


def _is_heading(text: str) -> bool:
    return (words(text) <= HEADING_MAX_WORDS and len(text) <= HEADING_MAX_CHARS
            and not text.endswith(SENTENCE_END) and ":" not in text)


def _letters(text: str) -> int:
    return sum(1 for c in text if c.isalpha())


def _join_block(pieces: list[_Text]) -> str:
    """One line per block: a lone number ("01", "1.") prefixes the next piece, a short
    heading above more text is followed by ": ", side-by-side pieces get " · "."""
    pieces = _in_rows(pieces, lambda t: t.box, lambda t: t.seq)
    texts = [p.text for p in pieces]
    if all(LONE_NUMBER.match(text) for text in texts):
        return ""
    out, prefix = "", ""
    for k, piece in enumerate(pieces):
        nxt = pieces[k + 1] if k + 1 < len(pieces) else None
        if nxt is not None and LONE_NUMBER.match(texts[k]):
            prefix += texts[k] + " "
            continue
        text = prefix + texts[k]
        prefix = ""
        out += text
        if nxt is None:
            break
        below = nxt.box.top >= piece.box.top + piece.box.height / 2
        if below and _is_heading(text):
            out += ": "
        elif below and text.endswith(SENTENCE_END):
            out += " "
        else:
            out += " · "
    return out


def _blocks(texts: list[_Text], parts: _Parts, released_groups: set[int], released_containers: set[int]) -> list[str]:
    blocks: list[_Block] = []
    grouped: dict[tuple[str, int], _Block] = {}
    loose: list[_Text] = []
    for t in texts:
        if t.table:
            blocks += [_Block(t.box, (t.seq, i), line=row) for i, row in enumerate(t.paragraphs)]
            continue
        if t.group is not None and t.group not in released_groups:
            grouped.setdefault(("group", t.group), _Block(parts.groups[t.group], (t.seq, 0))).pieces.append(t)
            continue
        container = _container_of(t, parts.containers) if t.group is None else None
        if container is not None and container not in released_containers:
            block = grouped.setdefault(("card", container), _Block(parts.containers[container], (t.seq, 0)))
            block.pieces.append(t)
        elif t.listing:
            blocks += [_Block(t.box, (t.seq, i), line=p) for i, p in enumerate(t.paragraphs)]
        else:
            loose.append(t)
    blocks += grouped.values()
    for column in _columns(loose):
        box = column[0].box
        for t in column[1:]:
            box = box.union(t.box)
        blocks.append(_Block(box, (min(t.seq for t in column), 0), pieces=column))
    ordered = _in_rows(blocks, lambda b: b.box, lambda b: b.seq)
    lines = [b.line if b.line is not None else _join_block(b.pieces) for b in ordered]
    return [line for line in lines if line]


def _fit_blocks(blocks: list[str], limit: int = FIELD_MAX) -> list[str]:
    """As many blocks as fit in ``limit`` characters joined by newlines; the last one is cut."""
    out: list[str] = []
    used = 0
    for block in blocks:
        room = limit - used - (1 if out else 0)
        if room <= 0:
            break
        out.append(block if len(block) <= room else block[:room].rstrip())
        used += len(out[-1]) + (1 if len(out) > 1 else 0)
    return [b for b in out if b]


def _notes(slide) -> str:
    if not slide.has_notes_slide:
        return ""
    frame = slide.notes_slide.notes_text_frame
    if frame is None:
        return ""
    return "\n".join(line for line in (clean(p.text) for p in frame.paragraphs) if line)


def extract_slide(slide, width: int = DEFAULT_SIZE[0], height: int = DEFAULT_SIZE[1]) -> dict[str, Any]:
    """{title, kicker, blocks, body, notes, visual} for one slide (spec 6.7)."""
    parts = _collect(slide, width, height)
    texts = [t for t in parts.texts if not _is_noise(t, height)]
    title = _pick_title(texts, height)
    kicker = _pick_kicker(texts, title) if title is not None else None
    taken = [t for t in (title, kicker) if t is not None]
    # A card or group that held the title is a header panel, not a card: anything
    # else in it is read as loose text.
    released_groups = {t.group for t in taken if t.group is not None}
    released_containers = {c for t in taken if t.group is None
                           for c in [_container_of(t, parts.containers)] if c is not None}
    rest = [t for t in texts if all(t is not other for other in taken)]
    blocks = _fit_blocks(_blocks(rest, parts, released_groups, released_containers))
    return {
        "title": cap(title.text if title else "", TITLE_MAX),
        "kicker": cap(kicker.text if kicker else "", TITLE_MAX),
        "blocks": blocks,
        "body": "\n".join(blocks),
        "notes": cap(_notes(slide)),
        "visual": parts.visual,
    }


def extract(prs) -> list[dict[str, Any]]:
    """[{position, title, kicker, blocks, body, notes, visual}] for every slide;
    ``no_text_found`` if all are empty."""
    width = int(prs.slide_width or DEFAULT_SIZE[0])
    height = int(prs.slide_height or DEFAULT_SIZE[1])
    slides = [{"position": i, **extract_slide(slide, width, height)} for i, slide in enumerate(prs.slides, start=1)]
    if not any(s["title"] or s["kicker"] or s["body"] or s["notes"] for s in slides):
        raise ImportRejected("no_text_found")
    return slides


def hidden_flags(prs) -> list[bool]:
    """True for slides hidden in the slide show (``show="0"``), which LibreOffice leaves out of its PDF."""
    return [slide._element.get("show") in ("0", "false") for slide in prs.slides]


def body_lines(body: str) -> list[str]:
    return [line for line in (body or "").splitlines() if line.strip()]


def slide_blocks(slide: dict[str, Any]) -> list[str]:
    """An extracted slide's blocks; rows analyzed before blocks existed have only ``body``."""
    blocks = slide.get("blocks")
    return list(blocks) if isinstance(blocks, list) else body_lines(slide.get("body") or "")


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def preview(slides: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The first 3 slides as found: title, kicker and up to 8 blocks of 140 characters (spec 6.7)."""
    out = []
    for s in slides[:PREVIEW_SLIDES]:
        blocks = slide_blocks(s)
        out.append({
            "position": s["position"], "title": s.get("title") or "", "kicker": s.get("kicker") or "",
            "blocks": [_short(b, PREVIEW_BLOCK_CHARS) for b in blocks[:PREVIEW_BLOCKS]],
            "more_blocks": max(0, len(blocks) - PREVIEW_BLOCKS),
        })
    return out
