"""Fillers, repeats, false starts and openers (spec 6.5).

Works on the transcript's tokens (``{w, s, e, p, kind}``; events are already
apart). Tokens are matched in lower case without punctuation; a "break" next to
a token is a comma or sentence punctuation, a segment boundary, or a gap of at
least ``PAUSE_S``.

Certain fillers (um, uh... and the Urdu matlab, yaani, acha) always count and
are Measured. The others depend on context and are shown as "likely":
sentence-start words, "like" and the phrase fillers. In "sort of like" and
"kind of like" the "like" is ordinary; the "sort of" or "kind of" still follows
the phrase rule.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from analysis.transcript import normalise, segment_ranges, sentence_ranges

PAUSE_S = 0.3
URDU_FILLERS = frozenset({"matlab", "yaani", "yani", "acha", "achha"})
SENTENCE_START_FILLERS = frozenset({"so", "well", "okay", "ok", "right", "basically", "actually"})
LIKE_NOT_AFTER = frozenset({"would", "i'd", "you'd", "we'd", "they'd", "feel", "feels", "felt",
                            "look", "looks", "looked", "seem", "seems", "just"})
LIKE_ORDINARY_AFTER = frozenset({("sort", "of"), ("kind", "of")})
PHRASE_FILLERS = frozenset({("you", "know"), ("i", "mean"), ("kind", "of"), ("sort", "of")})
PHRASE_NOT_BEFORE = frozenset({"that", "what", "how", "why", "if"})
ALLOWED_DOUBLES = frozenset({"that", "had"})
MAX_REPEAT_PHRASE = 3
_BREAK_PUNCT = (",", ";", ":", ".", "?", "!", "…", "—", "–")
_TRAILING_QUOTES = "\"'”’)]"


@dataclass
class Disfluency:
    fillers: list[dict[str, Any]] = field(default_factory=list)  # {w, s, e, i, n, certain, group}
    repeats: list[dict[str, Any]] = field(default_factory=list)  # {w, s, e, i, n}
    false_starts: list[dict[str, Any]] = field(default_factory=list)  # {w, s, e, i}
    openers: list[dict[str, Any]] = field(default_factory=list)  # {w, s, i}
    filler_tokens: frozenset[int] = frozenset()  # token indices counted as fillers
    repeat_tokens: frozenset[int] = frozenset()  # token indices of the second copies

    @property
    def certain(self) -> int:
        return sum(1 for f in self.fillers if f["certain"])

    @property
    def likely(self) -> int:
        return len(self.fillers) - self.certain

    def by_word(self) -> dict[str, int]:
        return dict(Counter(f["w"] for f in self.fillers).most_common())

    def by_word_split(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for f in self.fillers:
            row = out.setdefault(f["w"], {"certain": 0, "likely": 0})
            row["certain" if f["certain"] else "likely"] += 1
        return out


def _punct_after(token: str) -> bool:
    return token.rstrip(_TRAILING_QUOTES).endswith(_BREAK_PUNCT)


class _Tokens:
    def __init__(self, words: list[dict[str, Any]]):
        self.words = words
        self.keys = [normalise(w["w"]) for w in words]
        self.ranges = segment_ranges(words)
        self.seg_start = {a for a, _ in self.ranges}
        self.seg_end = {b - 1 for _, b in self.ranges}

    def break_after(self, i: int) -> bool:
        if i in self.seg_end or _punct_after(self.words[i]["w"]):
            return True
        return self.words[i + 1]["s"] - self.words[i]["e"] >= PAUSE_S

    def break_before(self, i: int) -> bool:
        return i in self.seg_start or self.break_after(i - 1)


def find_fillers(t: _Tokens) -> list[dict[str, Any]]:
    words, keys = t.words, t.keys
    counted: set[int] = set()
    hits: list[dict[str, Any]] = []

    def add(i: int, n: int, certain: bool, group: str) -> None:
        hits.append({"w": " ".join(keys[i:i + n]), "s": words[i]["s"], "e": words[i + n - 1]["e"],
                     "i": i, "n": n, "certain": certain, "group": group})
        counted.update(range(i, i + n))

    # Certain fillers first: they also decide where a segment's first real word is.
    for i, (word, key) in enumerate(zip(words, keys)):
        if word["kind"] == "filler":
            add(i, 1, True, "definite")
        elif word["kind"] == "word" and key in URDU_FILLERS:
            add(i, 1, True, "urdu")

    def previous_word(i: int) -> int | None:
        j = i - 1
        while j >= 0 and words[j]["kind"] != "word":
            j -= 1
        return j if j >= 0 else None

    # Sentence-start fillers: the segment's first word not already a filler
    # ("So, basically, ..." counts both), followed by a break.
    for a, b in t.ranges:
        i = a
        while i < b:
            if i in counted or words[i]["kind"] != "word":
                i += 1
                continue
            if keys[i] in SENTENCE_START_FILLERS and t.break_after(i):
                add(i, 1, False, "sentence_start")
                i += 1
                continue
            break

    for i, key in enumerate(keys):
        if i in counted or words[i]["kind"] != "word":
            continue
        nxt = keys[i + 1] if i + 1 < len(keys) else None
        if (key, nxt) in PHRASE_FILLERS and i + 1 not in counted and words[i + 1]["kind"] == "word":
            after = keys[i + 2] if i + 2 < len(keys) else None
            if (t.break_before(i) or t.break_after(i + 1)) and after not in PHRASE_NOT_BEFORE:
                add(i, 2, False, "phrase")
            continue
        if key == "like" and (t.break_before(i) or t.break_after(i)):
            j = previous_word(i)
            before = keys[j] if j is not None else None
            two_before = (keys[j - 1], before) if j is not None and j >= 1 else None
            if before not in LIKE_NOT_AFTER and two_before not in LIKE_ORDINARY_AFTER:
                add(i, 1, False, "like")
    hits.sort(key=lambda h: h["i"])
    return hits


def find_repeats(t: _Tokens, skip: set[int]) -> list[dict[str, Any]]:
    """The same word twice in a row, or a 2- or 3-word phrase repeated at once,
    inside one segment. Fillers and cut-offs between the copies are ignored
    ("the main purpose, um, the main purpose"). Each repeat counts once."""
    repeats: list[dict[str, Any]] = []
    for a, b in t.ranges:
        idx = [i for i in range(a, b) if i not in skip and t.words[i]["kind"] == "word" and t.keys[i]]
        keys = [t.keys[i] for i in idx]
        k = 0
        while k < len(idx):
            for n in range(MAX_REPEAT_PHRASE, 0, -1):
                first, second = keys[k:k + n], keys[k + n:k + 2 * n]
                if len(second) < n or first != second:
                    continue
                if n == 1 and first[0] in ALLOWED_DOUBLES:
                    continue
                copy = idx[k + n:k + 2 * n]
                repeats.append({"w": " ".join(first), "s": t.words[idx[k]]["s"], "e": t.words[copy[-1]]["e"],
                                "i": copy[0], "n": n, "tokens": copy})
                k += n  # the second copy may itself start the next repeat ("I would I would I would")
                break
            else:
                k += 1
    return repeats


def analyse(words: list[dict[str, Any]]) -> Disfluency:
    if not words:
        return Disfluency()
    t = _Tokens(words)
    fillers = find_fillers(t)
    filler_tokens = {i for f in fillers for i in range(f["i"], f["i"] + f["n"])}
    repeats = find_repeats(t, filler_tokens)
    repeat_tokens = {i for r in repeats for i in r.pop("tokens")}
    false_starts = [{"w": normalise(w["w"]) + "-", "s": w["s"], "e": w["e"], "i": i}
                    for i, w in enumerate(words) if w["kind"] == "cutoff"]
    openers = []  # per sentence (punctuation only), for the repeated-opener rule
    for a, b in sentence_ranges(words):
        first = next((i for i in range(a, b) if words[i]["kind"] == "word" and i not in filler_tokens
                      and t.keys[i]), None)
        if first is not None:
            openers.append({"w": t.keys[first], "s": words[first]["s"], "i": first})
    return Disfluency(fillers=fillers, repeats=repeats, false_starts=false_starts, openers=openers,
                      filler_tokens=frozenset(filler_tokens), repeat_tokens=frozenset(repeat_tokens))
