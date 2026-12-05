"""Speaking-time maths (spec 6.1).

Every length figure comes from one speaking rate (``SPEAKING_WPM``, 140 words a
minute). ``frontend/src/lib/timing.js`` implements the same functions, and both
are tested against ``shared/timing-cases.json``.

All rounding is done in integer arithmetic and rounds halves up, because
Python's built-in ``round`` rounds halves to even and JavaScript's
``Math.round`` does not.
"""

from __future__ import annotations

DEFAULT_WPM = 140
MIN_SLIDES = 3
MAX_SLIDES = 25

# Weights in tenths: the first and last slides get 0.7 of a normal slide's words.
_END_WEIGHT = 7
_MIDDLE_WEIGHT = 10


def word_count(text: str | None) -> int:
    """Words in a script: split on whitespace after trimming."""
    return len(text.split()) if text else 0


def target_words(duration_min: int, wpm: int = DEFAULT_WPM) -> int:
    return duration_min * wpm


def slide_count(duration_min: int) -> int:
    """min(25, max(3, round(1.1 x minutes))), computed exactly as round((11m + 5) / 10)."""
    return min(MAX_SLIDES, max(MIN_SLIDES, (11 * duration_min + 5) // 10))


def suggested_minutes(slides: int) -> int:
    """A talk length for an imported deck: about 1.1 slides a minute, 2 to 30 minutes.
    round(slides / 1.1), halves up, computed exactly as (20n + 11) // 22."""
    return min(30, max(2, (20 * slides + 11) // 22))


def _weights(n: int) -> list[int]:
    if n <= 0:
        return []
    if n == 1:
        return [_MIDDLE_WEIGHT]
    return [_END_WEIGHT] + [_MIDDLE_WEIGHT] * (n - 2) + [_END_WEIGHT]


def slide_budgets(target: int, n: int) -> list[int]:
    """Splits ``target`` words over ``n`` slides by weight; the budgets add up to exactly ``target``.

    Each slide gets its whole share, then the words left over go to the slides
    with the largest remainders. Ties go to middle slides first, then to the
    earlier slide.
    """
    weights = _weights(n)
    if not weights:
        return []
    total = sum(weights)
    shares = [divmod(target * w, total) for w in weights]
    budgets = [whole for whole, _ in shares]
    leftover = target - sum(budgets)
    is_end = [n > 1 and i in (0, n - 1) for i in range(n)]
    order = sorted(range(n), key=lambda i: (-shares[i][1], is_end[i], i))
    for i in order[:leftover]:
        budgets[i] += 1
    return budgets


def est_seconds(words: int, wpm: int = DEFAULT_WPM) -> int:
    """round(words / wpm x 60), halves up."""
    return (words * 120 + wpm) // (2 * wpm)


def format_deck_time(seconds: int) -> str:
    """"about N min", to the nearest whole minute and at least 1."""
    return f"about {max(1, (seconds * 2 + 60) // 120)} min"


def format_slide_time(seconds: int) -> str:
    """"about M:SS"."""
    minutes, secs = divmod(max(0, seconds), 60)
    return f"about {minutes}:{secs:02d}"
