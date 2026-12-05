"""The 10-brief prompt check (spec 7.5).

Runs each brief through the same code as the app (outline prompt and schema,
slide-count fit, script prompt and schema, layout fit, the one length fix) and
writes a Markdown report. The report does the countable checks (slide count,
total length within ±15%, figures that aren't in the brief) and gives hints for
the two a person judges (readable for the audience, transitions present).

Nothing is saved to Supabase and no quota rows are written: only Gemini is
called. Run by hand after a prompt change: ``python -m tests.prompt_eval``.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.services.content import script_job, timing
from app.services.content.outline import OUTLINE_CALL, fit_slide_count, outline_schema
from app.services.llm import prompts
from app.services.llm.gemini_gateway import AIError, LLMGateway

HERE = Path(__file__).resolve().parent
BRIEFS = HERE / "briefs.json"
LENGTH_TOLERANCE = script_job.LENGTH_TOLERANCE

# A figure: digits with a %, a decimal, two or more digits, or a scale word.
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?:\s?(?:%|percent|per cent))?", re.IGNORECASE)
_SPELLED_PERCENT = re.compile(r"\b[a-z-]+\s+(?:percent|per cent)\b", re.IGNORECASE)
_SCALE = re.compile(r"^\s*(?:million|billion|thousand|out of)\b", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\[ADD A SOURCE\]", re.IGNORECASE)
_SENTENCE = re.compile(r"[.!?]+(?:\s|$)")
# Words that tie a slide to the one before it (a hint for the reviewer, not a rule).
TRANSITION_CUES = (
    "so ", "now", "next", "let's", "let us", "that's why", "that is why", "which brings", "this brings",
    "building on", "after ", "but ", "then", "moving", "turning", "first", "second", "third", "finally",
    "here's", "here is", "with that", "so far", "we've seen", "we have seen", "another", "beyond",
    "to start", "to begin", "in short", "to sum up", "lastly", "having",
)


def load_briefs(path: Path = BRIEFS) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["briefs"]


def _brief(raw: dict[str, Any]) -> prompts.Brief:
    return prompts.Brief(topic=raw["topic"], audience=raw["audience"], duration_min=int(raw["duration_min"]),
                         goal=raw["goal"], tone=raw["tone"], notes=raw.get("notes") or "")


def _profile(raw: dict[str, Any]) -> prompts.SpeakerProfile | None:
    p = raw.get("profile")
    return prompts.SpeakerProfile(p["skill_level"], tuple(p.get("categories") or ())) if p else None


# -- Checks --------------------------------------------------------------------------

def _norm(number: str) -> str:
    """'1,500' -> '1500', '62 percent' -> '62%'."""
    n = re.sub(r"\s*(?:percent|per cent)", "%", number.lower().replace(",", ""))
    return n.replace(" ", "")


def figures(text: str) -> list[str]:
    """Figures in the text: numbers with %, decimals, numbers of 2+ digits, numbers before
    million / thousand / out of, and spelled-out percentages."""
    found = []
    for m in _NUMBER.finditer(text):
        raw = m.group(0)
        digits = re.sub(r"\D", "", raw.split(".")[0])
        if "%" in raw or "per" in raw.lower() or "." in raw or len(digits) >= 2 or _SCALE.match(text[m.end():]):
            found.append(raw.strip())
    found += [m.group(0) for m in _SPELLED_PERCENT.finditer(text)]
    return found


def invented_figures(output_texts: list[str], brief: dict[str, Any]) -> list[str]:
    """Figures in the output that the brief didn't give (topic, audience, notes, length)."""
    source = " ".join([brief["topic"], brief["audience"], brief.get("notes") or ""])
    allowed = {_norm(f) for f in figures(source)} | {_norm(n) for n in re.findall(r"\d[\d,]*", source)}
    allowed.add(str(brief["duration_min"]))
    out: list[str] = []
    for text in output_texts:
        for f in figures(text):
            key = _norm(f)
            bare = key.rstrip("%")
            if key not in allowed and bare not in allowed and f not in out:
                out.append(f)
    return out


def sentence_length(scripts: list[str]) -> float:
    words = sum(timing.word_count(s) for s in scripts)
    sentences = sum(max(1, len(_SENTENCE.findall(s))) for s in scripts if s.strip())
    return round(words / sentences, 1) if sentences else 0.0


def transition_slides(scripts: list[str]) -> int:
    """Slides after the first whose opening words link back or forward."""
    count = 0
    for script in scripts[1:]:
        opening = " ".join(script.lower().split()[:14]) + " "
        if any(cue in opening for cue in TRANSITION_CUES):
            count += 1
    return count


# -- Running one brief -------------------------------------------------------------------

@dataclass
class Result:
    brief: dict[str, Any]
    expected_slides: int
    target_words: int
    outline_slides: int = 0               # what Gemini returned, before the one-slide fit
    titles: list[str] = field(default_factory=list)
    slides: list[dict[str, Any]] = field(default_factory=list)
    budgets: list[int] = field(default_factory=list)
    words_before_fix: int = 0
    fixed: bool = False
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    error: str | None = None

    @property
    def words(self) -> int:
        return script_job.total_words(self.slides) if self.slides else 0

    @property
    def length_off(self) -> float:
        return (self.words - self.target_words) / self.target_words if self.target_words else 0.0

    @property
    def count_ok(self) -> bool:
        return len(self.slides) == self.expected_slides

    @property
    def length_ok(self) -> bool:
        return abs(self.length_off) <= LENGTH_TOLERANCE

    def output_texts(self) -> list[str]:
        texts = list(self.titles)
        for s in self.slides:
            texts += [s["script"], *s["bullets"], *s["talking_points"]]
            texts += [v for v in _flatten(s.get("layout_data") or {})]
        return texts

    @property
    def figures(self) -> list[str]:
        return invented_figures(self.output_texts(), self.brief)

    @property
    def passed(self) -> bool:
        return self.error is None and self.count_ok and self.length_ok and not self.figures


def _flatten(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _flatten(v)]
    if isinstance(value, list):
        return [s for v in value for s in _flatten(v)]
    return []


async def run_brief(gateway: LLMGateway, settings: Settings, raw: dict[str, Any], *, fix: bool = True) -> Result:
    brief, profile = _brief(raw), _profile(raw)
    n = timing.slide_count(brief.duration_min)
    target = timing.target_words(brief.duration_min, settings.speaking_wpm)
    result = Result(brief=raw, expected_slides=n, target_words=target)
    started = time.monotonic()
    spent = script_job.Spent()
    try:
        system, contents = prompts.outline_prompt(brief, profile, n)
        outline = await gateway.generate_json(kind="outline", model=settings.gemini_model_main, system=system,
                                              contents=contents, schema=outline_schema(n), **OUTLINE_CALL)
        spent.add(outline)
        result.outline_slides = len(outline.parsed.slides)
        slides = fit_slide_count(outline.parsed.slides, n)
        result.titles = [s.title for s in slides]

        budgets = timing.slide_budgets(target, len(slides))
        result.budgets = budgets
        system, contents = prompts.script_prompt(brief, profile, [(s.title, s.points) for s in slides], budgets)
        script = await gateway.generate_json(kind="script", model=settings.gemini_model_main, system=system,
                                             contents=contents, schema=script_job.script_schema(len(slides)),
                                             **script_job.SCRIPT_CALL)
        spent.add(script)
        fitted = script_job.fit_slides(script_job.in_order(script.parsed.slides), audience=brief.audience,
                                       duration_min=brief.duration_min)
        result.words_before_fix = script_job.total_words(fitted)
        off = script_job.off_budget(fitted, budgets, target)
        if off and fix:
            job = script_job.JobInput(
                deck={"id": f"eval-{raw['id']}", "source": "ai"},
                slides=[{"title": s.title, "bullets": [s.points]} for s in slides],
                brief=brief, profile=profile, budgets=budgets, target=target, duration_min=brief.duration_min,
            )
            revised = await script_job._fix_length(gateway, settings, job, fitted, off, spent)
            result.fixed = revised is not fitted
            fitted = revised
        result.slides = fitted
    except AIError as exc:
        spent.requests += exc.requests
        result.error = exc.code
    result.requests, result.input_tokens, result.output_tokens = spent.requests, spent.input_tokens, spent.output_tokens
    result.seconds = round(time.monotonic() - started, 1)
    return result


async def run_all(gateway: LLMGateway, settings: Settings, briefs: list[dict[str, Any]], *, fix: bool = True,
                  progress=print) -> list[Result]:
    results = []
    for raw in briefs:
        progress(f"{raw['id']}: {raw['topic']} ({raw['duration_min']} min) …")
        result = await run_brief(gateway, settings, raw, fix=fix)
        progress(f"  {'passed' if result.passed else 'needs a look'}"
                 + (f" (error: {result.error})" if result.error else ""))
        results.append(result)
    return results


# -- The report ----------------------------------------------------------------------------

def _yes(ok: bool) -> str:
    return "yes" if ok else "**no**"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_report(results: list[Result], *, model: str, started: str, fake: bool = False) -> str:
    passed = sum(r.passed for r in results)
    lines = [
        "# Prompt check report",
        "",
        f"- Run: {started}",
        f"- Model: `{model}`{' (GEMINI_FAKE: recorded replies, not a real check)' if fake else ''}",
        f"- Briefs: {len(results)}; automatic checks passed: {passed} of {len(results)}",
        f"- Gemini requests: {sum(r.requests for r in results)}; tokens in {sum(r.input_tokens for r in results):,}, "
        f"out {sum(r.output_tokens for r in results):,}",
        "",
        "The automatic checks are slide count, total length within ±15% of the target, and figures that aren't "
        "in the brief (each one listed must be removed or replaced with [ADD A SOURCE]). "
        "Readability and transitions are for a person: the hints below only point at where to look.",
        "",
        "| Brief | Audience | Min | Goal | Profile | Slides | Words (target) | Off | Figures not in brief | Pass |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        b = r.brief
        profile = (b.get("profile") or {}).get("skill_level", "none")
        if r.error:
            lines.append(f"| {b['id']} | {_cell(b['audience'])} | {b['duration_min']} | {b['goal']} | {profile} | "
                         f"error: `{r.error}` | | | | **no** |")
            continue
        figs = ", ".join(r.figures) or "none"
        lines.append(
            f"| {b['id']} | {_cell(b['audience'])} | {b['duration_min']} | {b['goal']} | {profile} | "
            f"{len(r.slides)}/{r.expected_slides} | {r.words} ({r.target_words}) | {r.length_off:+.0%} | "
            f"{_cell(figs)} | {_yes(r.passed)} |"
        )

    for r in results:
        b = r.brief
        lines += ["", f"## {b['id']}: {b['topic']}", "",
                  f"{b['audience']} · {b['duration_min']} min · {b['goal']} · {b['tone']}"
                  + (f" · profile: {b['profile']['skill_level']}" if b.get("profile") else "")]
        if b.get("notes"):
            lines.append(f"\nNotes in the brief: {b['notes']}")
        if r.error:
            lines += ["", f"Stopped with `{r.error}` after {r.requests} request(s)."]
            continue
        scripts = [s["script"] for s in r.slides]
        placeholders = sum(len(_PLACEHOLDER.findall(t)) for t in r.output_texts())
        lines += [
            "",
            "| Check | Result |",
            "| --- | --- |",
            f"| Slide count | {_yes(r.count_ok)}: {len(r.slides)} of {r.expected_slides}"
            + (f" (Gemini gave {r.outline_slides}, fitted)" if r.outline_slides != r.expected_slides else "") + " |",
            f"| Length within ±15% | {_yes(r.length_ok)}: {r.words} words for a target of {r.target_words} "
            f"({r.length_off:+.0%})" + (f"; {r.words_before_fix} before the length fix" if r.fixed else "") + " |",
            f"| Figures not in the brief | {_cell(', '.join(r.figures)) or 'none'} |",
            f"| [ADD A SOURCE] placeholders | {placeholders} |",
            f"| Hint: average sentence length | {sentence_length(scripts)} words |",
            f"| Hint: slides opening with a link | {transition_slides(scripts)} of {max(0, len(scripts) - 1)} |",
            f"| Requests, time | {r.requests}, {r.seconds} s |",
            "",
            "| # | Layout | Title | Words (budget) | Opening of the script |",
            "| --- | --- | --- | --- | --- |",
        ]
        for i, (title, s) in enumerate(zip(r.titles, r.slides), 1):
            budget = r.budgets[i - 1] if i - 1 < len(r.budgets) else 0
            opening = " ".join(s["script"].split()[:24])
            lines.append(f"| {i} | {s['layout']} | {_cell(title)} | {timing.word_count(s['script'])} ({budget}) | "
                         f"{_cell(opening)}… |")
        lines += ["", "<details><summary>Full scripts</summary>", ""]
        for i, (title, s) in enumerate(zip(r.titles, r.slides), 1):
            lines += [f"**{i}. {title}**", "", s["script"], ""]
        lines += ["</details>", "", "Reviewer: readable for this audience? ☐ yes ☐ no · transitions present? ☐ yes ☐ no",
                  "· notes: "]
    return "\n".join(lines) + "\n"
