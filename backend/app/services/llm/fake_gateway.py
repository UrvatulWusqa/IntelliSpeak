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
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from app.services.llm.gemini_gateway import AIError, Content, GenResult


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
