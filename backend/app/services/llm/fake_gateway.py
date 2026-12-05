"""A stand-in for ``GeminiGateway`` that never calls Gemini.

Used by the tests, and by demo mode (``GEMINI_FAKE=1``, spec 11.1) so a demo
still works when the free-plan limits run out.

Replies come from, in order:

1. replies queued for that kind with ``queue(kind, ...)``: a dict (the reply
   JSON) or an ``AIError`` to raise;
2. the recorded reply in ``{fixtures_dir}/{kind}.json``.

Every reply is validated against the schema the caller asked for, exactly as
the real gateway does, so a fixture that drifts from the schema fails loudly.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from app.services.llm.gemini_gateway import AIError, Content, GenResult


# An imported deck's script reply is the AI script's minus layouts, so the
# recorded script serves for both (the extra fields are ignored).
FIXTURE_FALLBACK = {"import_script": "script"}
_WANTED = re.compile(r"exactly (\d+) slides")


def wanted_slides(contents: list[Content]) -> int | None:
    """The slide count the prompt asks for ("Write exactly 6 slides."), if any."""
    for part in contents:
        if isinstance(part, str) and (m := _WANTED.search(part)):
            return int(m.group(1))
    return None


def fit_slides(reply: dict[str, Any], n: int) -> dict[str, Any]:
    """A recorded deck resized to n slides: the first and last kept, the middle ones
    repeated or dropped, positions renumbered. Demo mode then works for any length."""
    slides = reply.get("slides")
    if not isinstance(slides, list) or len(slides) < 2 or len(slides) == n or n < 2:
        return reply
    middle = slides[1:-1] or slides[:1]
    resized = [slides[0], *(middle[i % len(middle)] for i in range(n - 2)), slides[-1]]
    out = []
    for position, slide in enumerate(resized, start=1):
        slide = dict(slide)
        if "position" in slide:
            slide["position"] = position
        out.append(slide)
    return {**reply, "slides": out}


class FakeGateway:
    def __init__(self, replies: dict[str, list[Any]] | None = None, *, fixtures_dir: str | Path | None = None):
        self.queues: dict[str, list[Any]] = {kind: list(items) for kind, items in (replies or {}).items()}
        self.fixtures_dir = Path(fixtures_dir) if fixtures_dir else None
        self.calls: list[dict[str, Any]] = []

    def queue(self, kind: str, *replies: Any) -> None:
        self.queues.setdefault(kind, []).extend(replies)

    def _fixture(self, kind: str) -> dict[str, Any] | None:
        if self.fixtures_dir is None:
            return None
        path = self.fixtures_dir / f"{kind}.json"
        if not path.is_file() and kind in FIXTURE_FALLBACK:
            path = self.fixtures_dir / f"{FIXTURE_FALLBACK[kind]}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


    async def generate_json(
        self,
        *,
        kind: str,
        model: str,
        system: str,
        contents: list[Content],
        schema: type[BaseModel],
        temperature: float,
        max_output_tokens: int,
        timeout_s: float,
        thinking_budget: int | None = None,
        media_resolution: str | None = None,
    ) -> GenResult:
        self.calls.append(
            {
                "kind": kind,
                "model": model,
                "system": system,
                "contents": list(contents),
                "schema": schema,
                "temperature": temperature,
                "max_output_tokens": max_output_tokens,
                "timeout_s": timeout_s,
                "thinking_budget": thinking_budget,
                "media_resolution": media_resolution,
            }
        )

        queue = self.queues.get(kind)
        if queue:
            item = queue.pop(0)
            if isinstance(item, AIError):
                raise item
            record = {"reply": item}
        else:
            record = self._fixture(kind)
            if record is None:
                raise AIError("ai_unavailable", requests=0, reason=f"no fake reply for {kind}")
            n = wanted_slides(contents)
            if n is not None:
                record = {**record, "reply": fit_slides(record["reply"], n)}

        try:
            parsed = schema.model_validate(record["reply"])
        except ValidationError as exc:
            raise AIError("ai_bad_output", requests=1, reason="fake reply does not match the schema") from exc

        return GenResult(
            parsed=parsed,
            input_tokens=int(record.get("input_tokens", 0)),
            output_tokens=int(record.get("output_tokens", 0)),
            latency_ms=0,
            requests=1,
            model=f"fake:{model}",
        )
