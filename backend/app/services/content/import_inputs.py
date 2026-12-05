"""What the import script request sends (spec 6.3 step 4, 7.2).

Every slide goes as text: title, kicker, all of its blocks and its notes. Slides
whose text alone can't describe them (a picture, chart or diagram, almost no
text, or a grid of short cards) also go as an image, when the slide images are
ready. Images are sent at low media resolution, 1,024 px wide, at most 20 per
deck, and the whole request is kept under an estimated token budget so one
import fits the Gemini free plan. Everything here is pure apart from
``downscale``, which only touches bytes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

from PIL import Image

from app.services.content import timing
from app.services.content.pptx_extractor import slide_blocks
from app.services.llm import prompts
from app.services.llm.gemini_gateway import Content, ImagePart

IMAGE_WIDTH = 1024
MEDIA_RESOLUTION = "MEDIA_RESOLUTION_LOW"
FEW_WORDS = 15              # under this many words, the text can't carry the slide
SHORT_BLOCK_WORDS = 12      # a block under this many words is a card or label
MANY_SHORT_BLOCKS = 4       # this many short blocks is a grid, where layout matters
MIN_TEXT_CAP = 200          # per-slide characters; below this the text is sent as it is
CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class DeckSlide:
    position: int
    title: str
    kicker: str
    blocks: list[str]
    notes: str
    visual: bool = False     # has a picture, chart or SmartArt diagram

    @property
    def body(self) -> str:
        return "\n".join(self.blocks)

    @property
    def words(self) -> int:
        """Words on the slide itself (notes are not on the slide)."""
        return timing.word_count(" ".join([self.title, self.kicker, *self.blocks]))

    def prompt_slide(self) -> prompts.ImportedSlide:
        return prompts.ImportedSlide(title=self.title, kicker=self.kicker, text=self.body, notes=self.notes)


def deck_slides(extracted: list[dict[str, Any]] | None, rows: list[dict[str, Any]]) -> list[DeckSlide]:
    """One entry per slide row, from the import's extracted text where it has the slide
    (matched by position), else from the row's own title, bullets and notes."""
    found = {int(s["position"]): s for s in (extracted or []) if isinstance(s, dict) and "position" in s}
    out = []
    for row in rows:
        position = int(row["position"])
        s = found.get(position)
        if s is None:
            out.append(DeckSlide(position, row.get("title") or "", "", list(row.get("bullets") or []),
                                 row.get("speaker_notes") or ""))
            continue
        out.append(DeckSlide(position, s.get("title") or row.get("title") or "", s.get("kicker") or "",
                             slide_blocks(s), s.get("notes") or row.get("speaker_notes") or "",
                             bool(s.get("visual"))))
    return out


def needs_image(slide: DeckSlide) -> bool:
    """A picture, chart or diagram; under 15 words; or 4 or more blocks under 12 words each."""
    if slide.visual or slide.words < FEW_WORDS:
        return True
    return sum(1 for b in slide.blocks if timing.word_count(b) < SHORT_BLOCK_WORDS) >= MANY_SHORT_BLOCKS


def choose_images(slides: list[DeckSlide], available: set[int], limit: int) -> list[int]:
    """Positions to send an image for: slides that need one and have one, the fewest
    words first when there are more than ``limit``; returned in slide order."""
    wanted = [s for s in slides if s.position in available and needs_image(s)]
    wanted.sort(key=lambda s: (s.words, s.position))
    return sorted(s.position for s in wanted[: max(limit, 0)])


def estimate_tokens(system: str, text: str, images: int, tokens_per_image: int) -> int:
    """Characters / 4, plus a fixed cost per image (labels included in the characters)."""
    chars = len(system) + len(text) + sum(len(prompts.IMAGE_LABEL) + 3 for _ in range(images))
    return math.ceil(chars / CHARS_PER_TOKEN) + images * tokens_per_image


@dataclass
class Plan:
    system: str
    text: str
    images: list[int]               # positions, in slide order
    estimate: int
    cap: int                        # per-slide characters of text and notes
    dropped: list[int] = field(default_factory=list)   # images left out to fit the budget


def build(slides: list[DeckSlide], budgets: list[int], *, title: str, duration_min: int,
          profile: prompts.SpeakerProfile | None, images: list[int], cap: int,
          tokens_per_image: int) -> tuple[str, str, int]:
    system, text = prompts.import_script_prompt(
        title, duration_min, profile, [s.prompt_slide() for s in slides], budgets, images=images, cap=cap,
    )
    return system, text, estimate_tokens(system, text, len(images), tokens_per_image)


def plan_request(slides: list[DeckSlide], budgets: list[int], *, title: str, duration_min: int,
                 profile: prompts.SpeakerProfile | None, available: set[int], images_max: int,
                 token_budget: int, tokens_per_image: int) -> Plan:
    """Chooses the images and text cap. While the estimate is over budget, images go
    first (the slide with the most words first, since its text says the most), then
    the text is cut further per slide, as in spec 7.2."""
    chosen = choose_images(slides, available, images_max)
    words = {s.position: s.words for s in slides}
    cap = prompts.import_text_cap(len(slides))
    dropped: list[int] = []
    while True:
        system, text, estimate = build(slides, budgets, title=title, duration_min=duration_min, profile=profile,
                                       images=chosen, cap=cap, tokens_per_image=tokens_per_image)
        if estimate <= token_budget:
            break
        if chosen:
            drop = max(chosen, key=lambda p: (words.get(p, 0), p))
            chosen.remove(drop)
            dropped.append(drop)
            continue
        smaller = int(cap * token_budget / estimate) - 1
        if smaller < MIN_TEXT_CAP or smaller >= cap:
            break
        cap = smaller
    return Plan(system, text, chosen, estimate, cap, dropped)


def contents(text: str, images: list[tuple[int, bytes]]) -> list[Content]:
    """The slide list, then each image after its label."""
    out: list[Content] = [text]
    for position, data in images:
        out += [prompts.IMAGE_LABEL.format(position=position), ImagePart(data, "image/png")]
    return out


def downscale(data: bytes, width: int = IMAGE_WIDTH) -> bytes:
    """A slide PNG at most ``width`` pixels wide (rendered images are 1,600 px)."""
    with Image.open(BytesIO(data)) as image:
        image.load()
        if image.width > width:
            image = image.resize((width, max(1, round(image.height * width / image.width))), Image.LANCZOS)
        out = BytesIO()
        image.save(out, "PNG")
        return out.getvalue()
