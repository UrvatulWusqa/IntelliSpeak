"""Lays out one slide from its theme and layout recipe (spec 6.13). Mirrors
frontend/src/lib/slideDesign.js; both are checked against
shared/slide-design/compose-cases.json, so the preview and the export put every
box in the same place.

``compose`` returns plain elements in grid units: rect, oval and text.
"""

from __future__ import annotations

import math
from typing import Any

from app.services.content.slide_fit import design, em, fit_list, fit_pill, fit_text, text_height, themes, char_width

WAVE = [0.45, 0.8, 0.55, 1.0, 0.6, 0.35]
DEFAULT_SIGN_OFF = "Thank you · Questions?"


def r2(x: float) -> float:
    """Half-up to 2 decimals, the same as the JavaScript side."""
    return math.floor(x * 100 + 0.5) / 100


def colour(theme: dict, token: str) -> str:
    return token if token.startswith("#") else theme[token]


def default_subtitle(ctx: dict) -> str:
    if ctx.get("audience") and ctx.get("duration_min"):
        return f"{ctx['audience']} · {ctx['duration_min']} min"
    return ""


def _lines(items: list[str] | None) -> str:
    """Column items as lines; blank ones (left while typing) are skipped."""
    return "\n".join(i for i in (items or []) if i.strip())


def slide_texts(layout: str, slide: dict, ctx: dict) -> dict[str, Any]:
    """The text for each field of the layout, from the slide and its deck."""
    data = slide.get("layout_data") or {}
    bullets = [b for b in (slide.get("bullets") or []) if b.strip()]
    title = slide.get("title") or ""
    if layout == "title":
        return {"title": title, "subtitle": data.get("subtitle") or default_subtitle(ctx)}
    if layout == "section":
        return {"number": f"{ctx.get('section_number', 1):02d}", "title": title}
    if layout == "points":
        return {"number": f"{ctx.get('position', 1):02d}", "title": title, "items": bullets[:5]}
    if layout == "two_column":
        left, right = data.get("left") or {}, data.get("right") or {}
        return {
            "title": title,
            "leftHeading": left.get("heading") or "", "leftItems": _lines(left.get("items")),
            "rightHeading": right.get("heading") or "", "rightItems": _lines(right.get("items")),
        }
    if layout == "statement":
        return {"mark": "“", "quote": data.get("quote") or (bullets[0] if bullets else ""), "label": data.get("label") or ""}
    if layout == "closing":
        return {"title": title, "cta": data.get("cta") or (bullets[-1] if bullets else ""),
                "signOff": data.get("sign_off") or DEFAULT_SIGN_OFF}
    raise ValueError(f"unknown layout {layout}")


def _wave(shape: dict, fill: str) -> list[dict]:
    bar = shape["w"] / 11
    bars = []
    for i, part in enumerate(WAVE):
        h = shape["h"] * part
        bars.append({"type": "rect", "x": r2(shape["x"] + i * 2 * bar), "y": r2(shape["y"] + (shape["h"] - h) / 2),
                     "w": r2(bar), "h": r2(h), "fill": fill, "radius": r2(bar / 2)})
    return bars


def _text(role: str, box: dict, text: str, size: int, theme: dict, *, x=None, y=None, w=None, h=None,
          valign=None, align="left", color=None, weight=None) -> dict:
    return {
        "type": "text", "role": role,
        "x": r2(box["x"] if x is None else x), "y": r2(box["y"] if y is None else y),
        "w": r2(box["w"] if w is None else w), "h": r2(box["h"] if h is None else h),
        "text": text, "color": colour(theme, color or box["color"]), "size": size,
        "weight": weight or box["weight"], "valign": valign or box.get("valign", "top"), "align": align,
    }


def compose(theme_key: str, layout: str, slide: dict, ctx: dict | None = None) -> dict:
    """{background, elements, overflow}: everything needed to draw the slide."""
    ctx = ctx or {}
    theme = themes()["themes"].get(theme_key) or themes()["themes"]["indigo"]
    recipe = design()["layouts"][layout]
    texts = slide_texts(layout, slide, ctx)
    elements: list[dict] = []
    overflow: list[str] = []

    for shape in recipe.get("shapes", []):
        fill = colour(theme, shape["fill"])
        if shape["type"] == "wave":
            elements.extend(_wave(shape, fill))
        else:
            elements.append({"type": "rect", "x": shape["x"], "y": shape["y"], "w": shape["w"], "h": shape["h"],
                             "fill": fill, "radius": shape.get("radius", 0)})

    for role, box in recipe.get("text", {}).items():
        text = texts.get(role) or ""
        if not text.strip():
            continue
        size, over = fit_text(box, text)
        if over:
            overflow.append(role)
        elements.append(_text(role, box, text, size, theme))

    for role, box in recipe.get("list", {}).items():
        items = texts.get(role) or []
        if not items:
            continue
        size, over = fit_list(box, items)
        if over:
            overflow.append(role)
        unit = em(size)
        line = unit * design()["lineHeight"]
        marker = box["marker"]
        d = marker["diameter"] * unit
        y = box["y"]
        for i, item in enumerate(items):
            h = text_height(item, box["w"] - box["indent"], size, box["weight"])
            my = y + (line - d) / 2
            elements.append({"type": "oval", "x": r2(box["x"]), "y": r2(my), "w": r2(d), "h": r2(d),
                             "fill": colour(theme, marker["fill"])})
            elements.append(_text("itemNumber", box, str(i + 1), math.floor(size * marker["scale"] + 0.5), theme,
                                  x=box["x"], y=my, w=d, h=d, valign="middle", align="center",
                                  color=marker["color"], weight=marker["weight"]))
            elements.append(_text("item", box, item, size, theme, x=box["x"] + box["indent"], y=y,
                                  w=box["w"] - box["indent"], h=h, valign="top"))
            y += h + box["gap"] * unit

    for role, box in recipe.get("pill", {}).items():
        text = texts.get(role) or ""
        if not text.strip():
            continue
        size, over = fit_pill(box, text)
        if over:
            overflow.append(role)
        width = min(box["w"], len(text) * em(size) * char_width(box["weight"]) + 2 * box["padX"])
        elements.append({"type": "rect", "x": box["x"], "y": box["y"], "w": r2(width), "h": box["h"],
                         "fill": colour(theme, box["fill"]), "radius": r2(box["h"] / 2)})
        elements.append(_text(role, box, text, size, theme, x=box["x"] + box["padX"], w=width - 2 * box["padX"],
                              valign="middle", align="center"))

    return {"background": colour(theme, recipe["background"]), "elements": elements, "overflow": overflow}


def deck_contexts(slides: list[dict], deck: dict) -> list[dict]:
    """Per-slide context: position, section number, and the deck's audience and length."""
    out, sections = [], 0
    for i, s in enumerate(slides, 1):
        if s.get("layout") == "section":
            sections += 1
        out.append({"position": i, "section_number": max(1, sections), "audience": deck.get("audience"),
                    "duration_min": deck.get("duration_min")})
    return out
