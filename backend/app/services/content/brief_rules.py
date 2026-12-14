"""Checks on a presentation brief before any outline is generated (Module 2 spec FR2.2.1).

Every rule value is in ``RULES`` and the word lists are in ``brief_words/``. The
browser runs the same checks with the same values and byte-identical lists
(``frontend/src/lib/briefRules.js``, ``frontend/src/lib/briefWords/``), and the
tests run both against one list of cases (``tests/fixtures/brief_rules_cases.json``),
so the two can't drift apart.

The topic is split into tokens at spaces, and the punctuation around each token
("(AI)", "Pakistan,") is dropped. Each token is then:

* a **word**: letters (any script), with an apostrophe, hyphen or dot inside
  ("don't", "e-commerce", "Node.js");
* a **technical term**: capitals and digits ("COVID-19", "5G", "MP3", "PM2.5", "IPv6"),
  a language name with ++ or # ("C++", "C#"), or a known word with a number
  ("Web3", "Industry-4.0"). It counts as a recognisable word;
* a **number** or symbols ("3.0", "2024", "50%", "21st", "!!!"): neither good nor bad;
* **junk**: letters mixed with digits or symbols in any other way ("a123$").

A topic fails when:

* it is empty or under ``topic_min_chars`` characters;
* a token repeats one letter 4 or more times ("aaaa") or a 2- to 3-letter group
  3 or more times ("hahaha");
* more than half of its tokens with letters are junk or look mashed, or its
  letters joined across spaces contain a long keyboard run ("asd fgh jkl"). A
  word looks mashed when it has a run of neighbouring keys ("asdf"; "qwerty"
  itself is a word), a long run of consonants ("qwrtzp"), 3 or more letters and
  no vowel ("jkl"), or, when it is in neither word list, a sequence of 3 letters
  (counting the start and end of the word) that no listed word has ("zdfsew").
  A word in capitals is taken as an acronym ("HTML") and skips the vowel and
  letter-sequence checks, and a listed word or a stopword ("Mrs") is never mashed;
* it has fewer than ``topic_min_words`` words or technical terms (each part of a
  hyphenated word with 2 or more letters counts: "Quaid-e-Azam" is 2 words);
* none of its words is recognised and at least one of them looks made up. A
  word is recognised when it is in the English list (with common endings
  removed: "vaccines" is "vaccine") or the Roman Urdu list and is not a
  stopword ("the", "ka"); technical terms and words in another script (Urdu,
  which has no list here) count too. A word looks made up when it fails the
  mashing checks above ("zdfsew"). So a topic of names in neither list ("Mrs
  Dalloway", "Barack Obama") is not refused here: the AI's check decides.

A custom audience needs 3 to 100 characters and words by the same tests.
Each failure has a code that the API returns and the browser maps to a message.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path

RULES = {
    "topic_min_chars": 5,
    "topic_max_chars": 200,
    "topic_min_words": 2,
    "audience_other_min_chars": 3,
    "audience_other_max_chars": 100,
    "notes_max_chars": 1000,
    "same_letter_run": 4,
    "repeat_group_times": 3,
    "keyboard_run": 4,
    "keyboard_run_top_row": 5,
    "keyboard_run_joined": 6,
    "consonant_run": 6,
    "no_vowel_letters": 3,
    "known_word_min_letters": 2,
    "letter_sequence_min_letters": 4,
    "stem_min_letters": 3,
}

KEYBOARD_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
# Real words made of a keyboard run.
KEYBOARD_WORDS = frozenset({"qwerty", "qwertz", "azerty"})
VOWELS = frozenset("aeiouy")
# Endings removed to find a listed word: (ending, what replaces it), tried in order.
SUFFIXES = (
    ("s", ""), ("es", ""), ("ies", "y"), ("ed", ""), ("ed", "e"), ("ied", "y"), ("ing", ""), ("ing", "e"),
    ("er", ""), ("er", "e"), ("ers", ""), ("ers", "e"), ("est", ""), ("ly", ""), ("ily", "y"), ("ness", ""),
    ("ment", ""), ("ments", ""), ("al", ""), ("ally", ""), ("ation", ""), ("ation", "e"), ("ations", ""),
    ("ations", "e"), ("ity", ""), ("ities", ""),
)
# Punctuation dropped from both ends of a token.
EDGE_PUNCTUATION = "\"'“”‘’()[]{}<>,.;:!?…«»"
WORD_LISTS = ("english.txt", "roman_urdu.txt")
STOPWORDS_FILE = "stopwords.txt"
WORDS_DIR = Path(__file__).with_name("brief_words")

_SAME_LETTER = re.compile(r"(.)\1{%d,}" % (RULES["same_letter_run"] - 1))
_REPEATED_GROUP = re.compile(r"(.{2,3})\1{%d,}" % (RULES["repeat_group_times"] - 1))
_WORD_SHAPE = re.compile(r"L[Lm]*(?:-L[Lm]*)*")
_NUMBER_WITH_ENDING = re.compile(r"\d+(?:st|nd|rd|th|s|k|m|bn|x)", re.I | re.A)
_CAPS_AND_DIGITS = re.compile(r"(?=[A-Z0-9./-]*[A-Z])(?=[A-Z0-9./-]*\d)[A-Z0-9]+(?:[-./][A-Z0-9]+)*s?", re.A)
_CAPS_VERSION = re.compile(r"[A-Z]{2,}[a-z]{1,2}\d{1,3}", re.A)  # IPv6, iOS-like names in capitals
_LANGUAGE = re.compile(r"[A-Za-z]{1,3}(?:\+\+|#)", re.A)
_WORD_AND_NUMBER = re.compile(r"([A-Za-z]{2,})-?\d+(?:\.\d+)?", re.A)
_INNER_SEPARATORS = re.compile(r"['’.-]")


@dataclass(frozen=True)
class RuleError:
    field: str
    code: str


# -- the word lists -------------------------------------------------------------------------

def _read_list(name: str) -> list[str]:
    text = (WORDS_DIR / name).read_text("utf-8")
    return [line for line in text.split("\n") if line and not line.startswith("#")]


@cache
def _lists() -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """(listed words, stopwords, letter sequences of 3 found in listed words)."""
    words = frozenset(w for name in WORD_LISTS for w in _read_list(name))
    stopwords = frozenset(_read_list(STOPWORDS_FILE))
    sequences = set()
    for word in words:
        padded = f"^{word}$"
        sequences.update(padded[i:i + 3] for i in range(len(padded) - 2))
    return words, stopwords, frozenset(sequences)


def is_listed(word: str) -> bool:
    """``word`` (lowercase letters) or its stem with a common ending removed is in a word list."""
    words = _lists()[0]
    if word in words:
        return True
    for ending, replacement in SUFFIXES:
        if word.endswith(ending) and len(word) - len(ending) >= RULES["stem_min_letters"]:
            stem = word[: len(word) - len(ending)]
            if stem + replacement in words:
                return True
            if replacement == "" and len(stem) >= 2 and stem[-1] == stem[-2] and stem[:-1] in words:
                return True  # running -> run
    return False


# -- tokens ---------------------------------------------------------------------------------

def _char_class(c: str) -> str:
    if c.isalpha():
        return "L"
    if unicodedata.category(c).startswith("M"):
        return "m"
    if "0" <= c <= "9":
        return "9"
    if c in "'’-.":
        return "-"
    return "?"


def tokens(text: str) -> list[str]:
    stripped = (t.strip(EDGE_PUNCTUATION) for t in text.split())
    return [t for t in stripped if t]


def token_kind(token: str) -> str:
    """"word", "technical", "number" or "junk" (see the module docstring)."""
    shape = "".join(_char_class(c) for c in token)
    if "L" not in shape:
        return "number"
    if _WORD_SHAPE.fullmatch(shape):
        return "word"
    if _NUMBER_WITH_ENDING.fullmatch(token):
        return "number"
    if _CAPS_AND_DIGITS.fullmatch(token) or _CAPS_VERSION.fullmatch(token) or _LANGUAGE.fullmatch(token):
        return "technical"
    match = _WORD_AND_NUMBER.fullmatch(token)
    if match and is_listed(match.group(1).lower()):
        return "technical"
    return "junk"


def _latin(word: str) -> str:
    return "".join(c for c in word.lower() if "a" <= c <= "z")


def _letters(word: str) -> str:
    return "".join(c for c in word if c.isalpha())


# -- mashing and repeats ----------------------------------------------------------------------

def _longest_run(letters: str, row: str) -> int:
    """The longest stretch of ``letters`` that walks one way along ``row``, key by key."""
    pos = {c: i for i, c in enumerate(row)}
    best = 0
    for step in (1, -1):
        run, prev = 0, None
        for c in letters:
            if c in pos and prev in pos and pos[c] - pos[prev] == step:
                run += 1
            else:
                run = 1 if c in pos else 0
            best = max(best, run)
            prev = c
    return best


def keyboard_run(letters: str) -> tuple[int, int]:
    """(longest run on the top row, longest run on the two lower rows)."""
    top = _longest_run(letters, KEYBOARD_ROWS[0])
    lower = max(_longest_run(letters, row) for row in KEYBOARD_ROWS[1:])
    return top, lower


def _consonant_run(letters: str) -> int:
    best = run = 0
    for c in letters:
        run = 0 if c in VOWELS else run + 1
        best = max(best, run)
    return best


def has_unseen_sequence(letters: str) -> bool:
    """A sequence of 3 letters (with ^ and $ for the ends) that no listed word has."""
    sequences = _lists()[2]
    padded = f"^{letters}$"
    return any(padded[i:i + 3] not in sequences for i in range(len(padded) - 2))


def is_mashed(word: str) -> bool:
    letters = _latin(word)
    if not letters or letters in KEYBOARD_WORDS or letters in _lists()[1] or is_listed(letters):
        return False  # a listed word or a stopword ("Mrs") is never made up
    top, lower = keyboard_run(letters)
    if top >= RULES["keyboard_run_top_row"] or lower >= RULES["keyboard_run"]:
        return True
    alpha = _letters(word)
    if alpha.isupper():  # an acronym such as HTML or PTSD
        return False
    if _consonant_run(letters) >= RULES["consonant_run"]:
        return True
    if len(letters) >= RULES["no_vowel_letters"] and not VOWELS.intersection(letters):
        return True
    return (len(letters) >= RULES["letter_sequence_min_letters"] and letters == alpha.lower()
            and not is_listed(letters) and has_unseen_sequence(letters))


def has_repeats(token: str) -> bool:
    letters = _letters(token.lower())
    return bool(_SAME_LETTER.search(letters) or _REPEATED_GROUP.search(letters))


def _word_count(token: str, kind: str) -> int:
    """How many words a token is: each part between hyphens with 2 or more letters
    ("Quaid-e-Azam" is 2, "e-commerce" is 1), at least 1. A technical term is 1."""
    if kind != "word":
        return 1
    parts = sum(1 for part in token.split("-") if len(_letters(part)) >= RULES["known_word_min_letters"])
    return max(1, parts)


def is_recognised(token: str, kind: str) -> bool:
    """A technical term, or a word with a part (between hyphens or apostrophes) that is
    listed and not a stopword."""
    if kind == "technical":
        return True
    if kind != "word":
        return False
    if not _latin(token):
        return True  # another script (Urdu): no list to check it against, so the AI's check decides
    stopwords = _lists()[1]
    for part in _INNER_SEPARATORS.split(token.lower()):
        if len(part) >= RULES["known_word_min_letters"] and part not in stopwords and is_listed(part):
            return True
    return False


@dataclass(frozen=True)
class _Reading:
    with_letters: list[tuple[str, str]]  # (token, kind) for tokens that contain a letter
    words: int  # words and technical terms
    repeats: bool
    gibberish: bool
    recognised: bool
    made_up: bool  # a word fails the mashing checks


def _read(text: str) -> _Reading:
    kinds = [(t, token_kind(t)) for t in tokens(text)]
    with_letters = [(t, k) for t, k in kinds if k != "number"]
    plain = [t for t, k in with_letters if k == "word"]
    mashed = [t for t, k in with_letters if k == "word" and is_mashed(t)]
    bad = len(mashed) + sum(1 for _, k in with_letters if k == "junk")
    joined = "".join(_latin(t) for t in plain if _latin(t) not in KEYBOARD_WORDS)
    gibberish = bool(with_letters) and (bad * 2 > len(with_letters)
                                        or max(keyboard_run(joined)) >= RULES["keyboard_run_joined"])
    return _Reading(
        with_letters=with_letters,
        words=sum(_word_count(t, k) for t, k in with_letters if k in ("word", "technical")),
        repeats=any(has_repeats(t) for t, _ in with_letters),
        gibberish=gibberish,
        recognised=any(is_recognised(t, k) for t, k in with_letters),
        made_up=bool(mashed),
    )


# -- the checks -------------------------------------------------------------------------------

def check_topic(topic: str) -> str | None:
    text = (topic or "").strip()
    if not text:
        return "topic_required"
    if len(text) < RULES["topic_min_chars"]:
        return "topic_too_short"
    reading = _read(text)
    if reading.repeats:
        return "topic_repeats"
    if reading.gibberish:
        return "topic_gibberish"
    if reading.words < RULES["topic_min_words"]:
        return "topic_needs_words"
    if not reading.recognised and reading.made_up:
        return "topic_unrecognised"
    return None


def check_audience_other(audience: str, audience_other: str | None) -> str | None:
    if audience != "other":
        return None
    text = (audience_other or "").strip()
    if not text:
        return "audience_other_required"
    if not RULES["audience_other_min_chars"] <= len(text) <= RULES["audience_other_max_chars"]:
        return "audience_other_length"
    reading = _read(text)
    if not reading.words or reading.repeats or reading.gibberish or (not reading.recognised and reading.made_up):
        return "audience_other_invalid"
    return None


def check_brief(topic: str, audience: str, audience_other: str | None) -> list[RuleError]:
    """Every rule the brief breaks, topic first. Empty when the brief can be sent."""
    errors = []
    if code := check_topic(topic):
        errors.append(RuleError("topic", code))
    if code := check_audience_other(audience, audience_other):
        errors.append(RuleError("audience_other", code))
    return errors


# -- the AI's suggestions (server only) ------------------------------------------------------------

def content_words(text: str) -> set[str]:
    """The words of ``text`` that say what it is about: lowercase, no stopwords, at least 2 letters."""
    stopwords = _lists()[1]
    found = set()
    for token in tokens(text):
        for part in _INNER_SEPARATORS.split(token.lower()):
            if len(part) >= RULES["known_word_min_letters"] and part not in stopwords:
                found.add(part)
    return found


def _same_word(a: str, b: str) -> bool:
    """Equal, or the same word with another ending ("technology", "technologies")."""
    if a == b:
        return True
    shorter, longer = sorted((a, b), key=len)
    stem = shorter[:-2] if len(shorter) > 5 else shorter
    return len(stem) >= 4 and longer.startswith(stem)


def related_suggestions(topic: str, suggestions: list[str]) -> list[str]:
    """The suggestions that share a content word with the topic (FR2.2.1), without repeats."""
    mine = content_words(topic)
    kept: list[str] = []
    for suggestion in suggestions:
        text = suggestion.strip()
        if not text or text.lower() == topic.strip().lower() or text.lower() in (k.lower() for k in kept):
            continue
        if any(_same_word(a, b) for a in mine for b in content_words(text)):
            kept.append(text)
    return kept
