"""Text fitting for slide layouts (spec 6.13). Mirrors frontend/src/lib/slideFit.js.

Text is measured by an average character width rather than real font metrics,
so the browser preview and the exported .pptx pick the same font size and the
same line count. Both sides run shared/slide-design/fit-cases.json.

Units: the slide is a 1,600 x 900 grid (1 unit = 1/120 inch), so 1 point =
120/72 = 5/3 units. All arithmetic is written the same way in both languages.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

DESIGN_DIR = Path(__file__).resolve().parents[4] / "shared" / "slide-design"


@lru_cache
def design() -> dict:
    return json.loads((DESIGN_DIR / "layouts.json").read_text("utf-8"))


@lru_cache
def themes() -> dict:
    return json.loads((DESIGN_DIR / "themes.json").read_text("utf-8"))


def em(size: float) -> float:
    """One em of a ``size``-point font, in grid units."""
    return size * 5 / 3


def char_width(weight: int) -> float:
    return design()["charWidth"][str(weight)]


def max_chars(width: float, size: float, weight: int) -> int:
    return max(1, math.floor(width / (em(size) * char_width(weight))))


def count_lines(text: str, width: float, size: float, weight: int) -> int:
    """Lines after greedy word wrap; each paragraph (``\\n``) starts a new line."""
    limit = max_chars(width, size, weight)
    total = 0
    for paragraph in text.split("\n"):
        lines = 1
        used = 0
        for word in paragraph.split():
            n = len(word)
            if used and used + 1 + n <= limit:
                used += 1 + n
                continue
            if used:
                lines += 1
            # A word longer than a line breaks across lines.
            lines += (n - 1) // limit
            used = n - ((n - 1) // limit) * limit
        total += lines
    return total


def text_height(text: str, width: float, size: float, weight: int) -> float:
    return count_lines(text, width, size, weight) * em(size) * design()["lineHeight"]


def fit_text(box: dict, text: str) -> tuple[int, bool]:
    """(size, overflow): the largest allowed size whose text fits the box."""
    for size in box["sizes"]:
        if text_height(text, box["w"], size, box["weight"]) <= box["h"]:
            return size, False
    return box["sizes"][-1], True


def list_height(items: list[str], box: dict, size: float) -> float:
    width = box["w"] - box["indent"]
    heights = [text_height(item, width, size, box["weight"]) for item in items]
    return sum(heights) + box["gap"] * em(size) * max(0, len(items) - 1)


def fit_list(box: dict, items: list[str]) -> tuple[int, bool]:
    for size in box["sizes"]:
        if list_height(items, box, size) <= box["h"]:
            return size, False
    return box["sizes"][-1], True


def fit_pill(box: dict, text: str) -> tuple[int, bool]:
    """A pill holds one line."""
    for size in box["sizes"]:
        if count_lines(text, box["w"] - 2 * box["padX"], size, box["weight"]) == 1:
            return size, False
    return box["sizes"][-1], True


def fit_size(layout: str, field: str, content: str | list[str]) -> tuple[int, bool]:
    """``fitSize(layout, field, text)`` of spec 6.13."""
    recipe = design()["layouts"][layout]
    if field in recipe.get("list", {}):
        return fit_list(recipe["list"][field], list(content))
    if field in recipe.get("pill", {}):
        return fit_pill(recipe["pill"][field], str(content))
    return fit_text(recipe["text"][field], str(content))
