"""The verbatim transcript (spec 4.3 and 6.4).

CrisperWhisper returns words with start, end and confidence. This module turns
them into ``{w, s, e, p, kind}`` words, keeps other bracketed sounds as events,
and splits sentence-like segments. ``kind`` is decided from the text: the
library only fills its own ``kind`` when its optional forced aligner runs.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

# Spec 6.5 "definite fillers", bracketed ([um]) or plain (um).
DEFINITE_FILLERS = frozenset({"um", "uh", "umm", "uhh", "er", "erm", "ah", "hmm", "mm"})
SEGMENT_GAP_S = 1.5
_SURROUNDING = ".,!?;:\"'“”‘’()"
_SENTENCE_END = re.compile(r"[.?!][\"'”’)]*$")


class RawWord(Protocol):
    word: str
    start: float | None
    end: float | None
    probability: float | None


def normalise(token: str) -> str:
    """Lower case without brackets or punctuation, for matching ("[Um]," -> "um")."""
    return re.sub(r"[^\w'-]", "", token.lower()).strip("-'")


def classify(token: str) -> str:
    """word, filler, cutoff, or event (a bracketed sound that is not a filler)."""
    core = token.strip().strip(_SURROUNDING)
    if len(core) >= 2 and core.startswith("[") and core.endswith("]"):
        return "filler" if normalise(core) in DEFINITE_FILLERS else "event"
    if normalise(core) in DEFINITE_FILLERS:
        return "filler"
    if len(core) > 1 and core.endswith("-") and core[:-1].strip("-"):
        return "cutoff"
    return "word"


def build_segments(words: list[dict[str, Any]], gap_s: float = SEGMENT_GAP_S) -> list[dict[str, Any]]:
    """Splits after sentence punctuation and at silences of ``gap_s`` or more."""
    segments: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []

    def close() -> None:
        if current:
            segments.append({"s": current[0]["s"], "e": current[-1]["e"],
                             "text": " ".join(w["w"] for w in current)})
            current.clear()

    for word in words:
        if current and word["s"] - current[-1]["e"] >= gap_s:
            close()
        current.append(word)
        if _SENTENCE_END.search(word["w"]):
            close()
    close()
    return segments


@dataclass
class Transcript:
    model: str
    model_version: str | None
    language: str
    duration_s: float
    text: str
    words: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    segments: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_words(cls, raw: Iterable[RawWord], *, text: str, model: str, model_version: str | None,
                   duration_s: float, language: str = "en") -> Transcript:
        words: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        for item in raw:
            token = (item.word or "").strip()
            if not token or item.start is None or item.end is None:
                continue
            start = round(float(item.start), 2)
            if start >= duration_s:  # a word after the end of the audio is a decoding artefact
                continue
            end = round(min(max(float(item.end), start), duration_s), 2)
            kind = classify(token)
            if kind == "event":
                events.append({"w": token, "s": start, "e": end})
                continue
            prob = None if item.probability is None else round(float(item.probability), 3)
            words.append({"w": token, "s": start, "e": end, "p": prob, "kind": kind})
        return cls(model=model, model_version=model_version, language=language,
                   duration_s=round(duration_s, 2), text=(text or "").strip(), words=words,
                   events=events, segments=build_segments(words))

    def summary(self) -> dict[str, Any]:
        """Counts only (no transcript text), safe to log and print."""
        kinds = Counter(w["kind"] for w in self.words)
        fillers = Counter(normalise(w["w"]) for w in self.words if w["kind"] == "filler")
        return {
            "duration_s": self.duration_s,
            "words": kinds["word"],
            "fillers": kinds["filler"],
            "cutoffs": kinds["cutoff"],
            "events": len(self.events),
            "segments": len(self.segments),
            "filler_words": dict(fillers.most_common()),
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Transcript:
        return cls(**{k: data[k] for k in ("model", "model_version", "language", "duration_s", "text")},
                   words=list(data.get("words", [])), events=list(data.get("events", [])),
                   segments=list(data.get("segments", [])))

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> Transcript:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def row(self, session_id: str, user_id: str) -> dict[str, Any]:
        """The ``public.transcripts`` row."""
        return {"session_id": session_id, "user_id": user_id, **self.to_dict()}
