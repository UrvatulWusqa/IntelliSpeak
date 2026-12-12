"""The verbatim transcript (spec 4.3 and 6.4).

CrisperWhisper returns words with start, end and confidence. This module turns
them into ``{w, s, e, p, kind}`` words, keeps other bracketed sounds as events,
and splits sentence-like segments. ``kind`` is decided from the text: the
library only fills its own ``kind`` when its optional forced aligner runs.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

# Spec 6.5 "definite fillers", bracketed ([um]) or plain (um).
DEFINITE_FILLERS = frozenset({"um", "uh", "umm", "uhh", "er", "erm", "ah", "hmm", "mm"})
SEGMENT_GAP_S = 1.5
# Whisper loops (spec 6.4): a phrase of 2 to 8 words repeated 4 or more times
# in a row. A single word needs 8 in a row: "I I I I" is a real stutter, which
# verbatim transcription must keep as fluency evidence.
LOOP_MIN_REPEATS = 4
LOOP_MIN_REPEATS_ONE_WORD = 8
LOOP_MAX_PHRASE = 8
log = logging.getLogger("analysis.transcript")
_SURROUNDING = ".,!?;:\"'“”‘’()"
_SENTENCE_END = re.compile(r"[.?!][\"'”’)]*$")


class RawWord(Protocol):
    word: str
    start: float | None
    end: float | None
    probability: float | None


def normalise(token: str) -> str:
    """Lower case without brackets or punctuation, for matching ("[Um]," -> "um", "I’d" -> "i'd")."""
    return re.sub(r"[^\w'-]", "", token.lower().replace("’", "'").replace("‘", "'")).strip("-'")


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


def _periodic(phrase: list[str]) -> bool:
    """True when the phrase is a shorter unit repeated ("no no"), which the shorter length handles."""
    n = len(phrase)
    return any(n % k == 0 and phrase == phrase[:k] * (n // k) for k in range(1, n))


def collapse_loops(words: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Keeps the first copy of a looping phrase. Returns the words and how many were dropped."""
    keys = [normalise(w["w"]) for w in words]
    out: list[dict[str, Any]] = []
    dropped = 0
    i = 0
    while i < len(words):
        for n in range(LOOP_MAX_PHRASE, 0, -1):
            phrase = keys[i:i + n]
            if len(phrase) < n or not all(phrase) or _periodic(phrase):
                continue
            repeats = 1
            while keys[i + repeats * n:i + (repeats + 1) * n] == phrase:
                repeats += 1
            if repeats >= (LOOP_MIN_REPEATS_ONE_WORD if n == 1 else LOOP_MIN_REPEATS):
                out.extend(words[i:i + n])
                dropped += (repeats - 1) * n
                i += repeats * n
                break
        else:
            out.append(words[i])
            i += 1
    return out, dropped


def ends_sentence(token: str) -> bool:
    return bool(_SENTENCE_END.search(token))


def segment_ranges(words: list[dict[str, Any]], gap_s: float = SEGMENT_GAP_S) -> list[tuple[int, int]]:
    """Token index ranges ``[start, end)`` of the segments: split after sentence
    punctuation and at silences of ``gap_s`` or more."""
    ranges: list[tuple[int, int]] = []
    start = 0
    for i, word in enumerate(words):
        if i > start and word["s"] - words[i - 1]["e"] >= gap_s:
            ranges.append((start, i))
            start = i
        if ends_sentence(word["w"]):
            ranges.append((start, i + 1))
            start = i + 1
    if start < len(words):
        ranges.append((start, len(words)))
    return ranges


def sentence_ranges(words: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """Token index ranges ``[start, end)`` of the sentences: split only after
    sentence punctuation (. ? !), never at silences. Openers and boundary pauses
    use these, so a long mid-sentence pause stays mid-sentence."""
    return segment_ranges(words, gap_s=float("inf"))


def sentence_ends(words: list[dict[str, Any]]) -> set[int]:
    """Indices of tokens that end with . ? or ! (a pause after one is a boundary pause)."""
    return {i for i, w in enumerate(words) if ends_sentence(w["w"])}


def build_segments(words: list[dict[str, Any]], gap_s: float = SEGMENT_GAP_S) -> list[dict[str, Any]]:
    return [{"s": words[a]["s"], "e": words[b - 1]["e"], "text": " ".join(w["w"] for w in words[a:b])}
            for a, b in segment_ranges(words, gap_s)]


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
                   duration_s: float, language: str = "en", offset_s: float = 0.0) -> Transcript:
        """``offset_s`` is silence added before the audio for the model; it is
        taken off every time, and anything heard only inside it is dropped."""
        words: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        for item in raw:
            token = (item.word or "").strip()
            if not token or item.start is None or item.end is None:
                continue
            raw_start, raw_end = float(item.start) - offset_s, float(item.end) - offset_s
            if raw_end <= 0:  # entirely inside the added silence
                continue
            start = round(max(0.0, raw_start), 2)
            if start >= duration_s:  # a word after the end of the audio is a decoding artefact
                continue
            end = round(min(max(raw_end, start), duration_s), 2)
            kind = classify(token)
            if kind == "event":
                events.append({"w": token, "s": start, "e": end})
                continue
            prob = None if item.probability is None else round(float(item.probability), 3)
            words.append({"w": token, "s": start, "e": end, "p": prob, "kind": kind})
        words, looped = collapse_loops(words)
        if looped:
            log.warning("transcript loop collapsed words_dropped=%s", looped)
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
