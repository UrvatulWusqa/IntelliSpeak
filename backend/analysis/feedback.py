"""Observations, summary, strengths and recommendations (spec 6.11 and 6.12).

All text comes from templates filled with the measured values: no AI. The
numbers (thresholds, counts) are in ``analysis/scoring/speech_v1_2.yaml``.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from analysis.score import LONG_PAUSE_S, Rates, load_config

NUMBER_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine"}
AREA_SUBSCORE = {"steady_pace": "pace", "filler_words": "fluency", "pausing": "pausing",
                 "vocal_variety": "vocal_variety"}
QUOTE_WORDS = 4  # words of the next sentence quoted after a strong pause


def _count(n: int) -> str:
    return NUMBER_WORDS.get(n, str(n))


def _display(word: str) -> str:
    return "I" if word == "i" else word[:1].upper() + word[1:]


def _obs(t: float, t_end: float, kind: str, severity: int, positive: bool, text: str, metric: str,
         effect: float) -> dict[str, Any]:
    return {"t": round(t, 2), "t_end": round(t_end, 2), "type": kind, "severity": severity,
            "positive": positive, "text": text, "metric": metric, "_effect": effect}


def _merge(spans: list[tuple[float, float, Any]]) -> list[tuple[float, float, list[Any]]]:
    """Merges overlapping or touching (start, end, item) spans, keeping their items."""
    out: list[tuple[float, float, list[Any]]] = []
    for s, e, item in sorted(spans, key=lambda x: x[0]):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e), out[-1][2] + [item])
        else:
            out.append((s, e, [item]))
    return out


def _clusters(times: list[tuple[float, Any]], window: float, minimum: int) -> list[list[tuple[float, Any]]]:
    """Groups of ``minimum`` or more events where some ``window``-second stretch holds that many."""
    times = sorted(times, key=lambda x: x[0])
    spans = []
    for i, (t, _) in enumerate(times):
        inside = [x for x in times[i:] if x[0] < t + window]
        if len(inside) >= minimum:
            spans.append((t, inside[-1][0], inside))
    return [sorted({id(x): x for group in items for x in group}.values(), key=lambda x: x[0])
            for _, _, items in _merge(spans)]


def _next_words(words: list[dict[str, Any]], after: float) -> str:
    following = [w["w"] for w in words if w["s"] >= after - 1e-6 and w["kind"] == "word"][:QUOTE_WORDS]
    if not following:
        return ""
    return " ".join(following).rstrip(".,;:!?") + "…"


# -- observations (6.11) ------------------------------------------------------------------

def observations(measures: dict[str, Any], voice: dict[str, Any] | None, words: list[dict[str, Any]],
                 cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The observations to show: every rule's findings, then ``select``."""
    cfg = cfg or load_config()
    return select(find_observations(measures, voice, words, cfg), cfg["observations"]["max_shown"])


def find_observations(measures: dict[str, Any], voice: dict[str, Any] | None, words: list[dict[str, Any]],
                      cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every rule's findings, overlapping ones of a type merged, before selection."""
    c = (cfg or load_config())["observations"]
    found: list[dict[str, Any]] = []
    ev = measures["events"]
    avg = measures["metrics"]["avg_wpm"]["value"]

    lo, hi = c["strong_pause_s"]
    for p in ev["pauses"]:
        if p["boundary"] and lo <= p["d"] <= hi:
            quote = _next_words(words, p["e"])
            text = f"Strong pause before you said “{quote}”" if quote else f"Strong {p['d']:.1f}-second pause between ideas"
            found.append(_obs(p["s"], p["e"], "strong_pause", 1, True, text, "pauses", (p["d"] - lo) / (hi - lo)))
        elif not p["boundary"] and p["d"] > c["hesitation_pause_s"]:
            found.append(_obs(p["s"], p["e"], "hesitation_pause", 2, False,
                              f"{p['d']:.1f}-second pause in the middle of a sentence", "long_pauses",
                              (p["d"] - c["hesitation_pause_s"]) / c["hesitation_pause_s"]))

    if avg:
        sections = [s for s in measures["pace_segments"] if s["words"] >= c["section_min_words"]]
        fast = max(c["fast_wpm"], avg * c["fast_ratio"])
        slow = min(c["slow_wpm"], avg * c["slow_ratio"])
        for s, e, items in _merge([(x["s"], x["e"], x) for x in sections if x["wpm"] > fast]):
            top = max(x["wpm"] for x in items)
            found.append(_obs(s, e, "fast_section", 2, False, f"Pace rose to about {top} wpm during this part",
                              "avg_wpm", top / fast - 1))
        for s, e, items in _merge([(x["s"], x["e"], x) for x in sections if x["wpm"] < slow]):
            low = min(x["wpm"] for x in items)
            found.append(_obs(s, e, "slow_section", 1, False, f"Pace dropped to about {low} wpm here",
                              "avg_wpm", 1 - low / slow))

    window = c["filler_window_s"]
    for group in _clusters([(f["s"], f) for f in ev["fillers"]], window, c["filler_cluster"]):
        items = [f for _, f in group]
        n = len(items)
        counts = Counter(f["w"] for f in items).most_common(3)
        listed = ", ".join(f"“{w}” ×{k}" if k > 1 else f"“{w}”" for w, k in counts)
        span = items[-1]["e"] - items[0]["s"]
        seconds = window if span <= window else round(span)
        found.append(_obs(items[0]["s"], items[-1]["e"], "filler_cluster",
                          3 if n >= c["filler_cluster_high"] else 2, False,
                          f"{n} filler words in {seconds} seconds. You said {listed}", "fillers_total",
                          n / c["filler_cluster_high"]))

    openers = measures["openers"]
    i = 0
    while i < len(openers):
        j = i
        while j + 1 < len(openers) and openers[j + 1]["w"] == openers[i]["w"]:
            j += 1
        run = j - i + 1
        if run >= c["repeated_opener"]:
            found.append(_obs(openers[i]["s"], openers[j]["s"], "repeated_opener", 2, False,
                              f"You said “{_display(openers[i]['w'])}” to start {_count(run)} sentences in a row",
                              "openers", run / 5))
        i = j + 1

    restarts = [(r["s"], f"{r['w']} {r['w']}") for r in ev["repeats"]] + [(f["s"], f["w"]) for f in ev["false_starts"]]
    for group in _clusters(restarts, c["repetition_window_s"], c["repetition_count"]):
        examples = ", ".join(f"“{text}”" for _, text in group[:3])
        found.append(_obs(group[0][0], group[-1][0], "repetition", 1, False, f"Several restarts here. You said {examples}",
                          "repeats", len(group) / 4))

    windows = (voice or {}).get("windows", {})
    flat = [(w["s"], w["e"], w) for w in windows.get("pitch", [])
            if w["range_st"] is not None and w["range_st"] < c["monotone_st"]]
    for s, e, items in _merge(flat):
        seconds = max(45, round((e - s) / 5) * 5)
        least = min(w["range_st"] for w in items)
        found.append(_obs(s, e, "monotone_stretch", 2, False, f"Your voice stayed flat for about {seconds} seconds",
                          "pitch_range", (c["monotone_st"] - least) / c["monotone_st"]))
    quiet = [(w["s"], w["e"], w) for w in windows.get("loudness", [])
             if w["rel_db"] is not None and w["rel_db"] <= c["quiet_db"]]
    for s, e, items in _merge(quiet):
        lowest = min(w["rel_db"] for w in items)
        found.append(_obs(s, e, "quiet_section", 1, False, "Your voice got much quieter here", "loudness_variation",
                          (c["quiet_db"] - lowest) / abs(c["quiet_db"])))
    return found


def select(found: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Rank by severity then size of effect, keep at least one positive, take the top ``limit``, sort by time."""
    ranked = sorted(found, key=lambda o: (-o["severity"], -o["_effect"], o["t"]))
    chosen = ranked[:limit]
    positives = [o for o in ranked if o["positive"]]
    if positives and not any(o["positive"] for o in chosen):
        best = max(positives, key=lambda o: o["_effect"])
        chosen = chosen[:limit - 1] + [best] if limit > 0 else []
    return [{k: v for k, v in o.items() if k != "_effect"} for o in sorted(chosen, key=lambda o: o["t"])]


# -- summary and strengths (6.12) ------------------------------------------------------------

def _clause(area: str, sub: int, measures: dict[str, Any], r: Rates, cfg: dict[str, Any]) -> str:
    good, fair = cfg["summary"]["good"], cfg["summary"]["fair"]
    rec = cfg["recommendations"]
    m = measures["metrics"]
    if area == "pace":
        wpm = m["avg_wpm"]["value"]
        if sub >= good:
            reading = measures.get("pace_reading", "")
            extra = reading[reading.index(", with one faster"):].rstrip(".") if ", with one faster" in reading else ""
            return f"your pace was mostly steady at {wpm} wpm{extra}"
        if wpm > rec["fast_wpm"]:
            return f"you spoke quickly, at about {wpm} wpm"
        if wpm < rec["slow_wpm"]:
            return f"your pace was on the slow side, at about {wpm} wpm"
        return f"your pace changed a lot across the talk, averaging {wpm} wpm"
    if area == "fluency":
        total = m["fillers_total"]["value"]
        if sub >= good:
            return "you used no filler words" if total == 0 else "filler words were rare"
        if sub >= fair:
            return f"a few filler words crept in ({total} in all)"
        return f"filler words came up often, about {round(m['fillers_total']['per_min'] or 0)} a minute"
    if area == "pausing":
        if sub >= good:
            return "you paused well between ideas"
        if r.continuity is not None and r.continuity > cfg["pausing"]["continuity_over"]:
            return "you hardly paused, so ideas ran together"
        if r.long_mid_pm >= rec["long_mid_per_min"]:
            return "some long pauses fell in the middle of sentences"
        if r.boundary_pm < rec["boundary_per_min_below"]:
            return "you rarely paused between ideas"
        return "your pausing was a little uneven"
    if sub >= good:
        return "your voice had good variety"
    if sub >= fair:
        return "your voice had some variety"
    return "your voice stayed fairly flat"


def _sentence(clauses: list[str]) -> str:
    text = clauses[0] if len(clauses) == 1 else ", ".join(clauses[:-1]) + ", and " + clauses[-1]
    return text[:1].upper() + text[1:] + "."


def summary(subs: dict[str, int | None], measures: dict[str, Any], r: Rates, cfg: dict[str, Any] | None = None) -> str:
    """Two sentences: the subscore furthest from its ideal, then the next two."""
    cfg = cfg or load_config()
    order = sorted((k for k, v in subs.items() if v is not None), key=lambda k: (subs[k], list(subs).index(k)))
    clauses = [_clause(k, subs[k], measures, r, cfg) for k in order[:3]]
    if not clauses:
        return ""
    return " ".join(_sentence(part) for part in ([clauses[0]], clauses[1:]) if part)


STRENGTHS = {
    "pace": lambda m: f"A comfortable pace of about {m['avg_wpm']['value']} wpm",
    "fluency": lambda m: "No filler words" if m["fillers_total"]["value"] == 0 else "Few filler words",
    "pausing": lambda m: "Good pauses between ideas",
    "vocal_variety": lambda m: "A lively voice with good pitch variety",
}


def strengths(subs: dict[str, int | None], measures: dict[str, Any], cfg: dict[str, Any] | None = None) -> list[str]:
    c = (cfg or load_config())["strengths"]
    best = sorted((k for k, v in subs.items() if v is not None and v >= c["min_subscore"]),
                  key=lambda k: (-subs[k], list(subs).index(k)))
    return [STRENGTHS[k](measures["metrics"]) for k in best[:c["count"]]]


# -- recommendations (6.12) -----------------------------------------------------------------

@dataclass(frozen=True)
class Context:
    """The user's settings for the recommendations; defaults when they can't be read."""
    skill_level: str = "beginner"
    concise_cues: bool = True
    catalog: tuple[dict[str, Any], ...] | None = None  # exercise_catalog rows: id, focus_area, skill_levels, sort_order


def exercises_for(key: str, area: str, ctx: Context, cfg: dict[str, Any]) -> list[str]:
    preferred = list(cfg["recommendations"]["exercises"].get(key, []))
    if ctx.catalog is None:
        return preferred[:2]
    available = [row["id"] for row in sorted(ctx.catalog, key=lambda row: row.get("sort_order", 0))
                 if row["focus_area"] == area and ctx.skill_level in row.get("skill_levels", [])]
    chosen = [x for x in preferred if x in available] + [x for x in available if x not in preferred]
    return chosen[:2]


def _fast_sections(measures: dict[str, Any], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Pace-chart segments above max(170, average x 1.2), as in the fast_section observation."""
    c = cfg["observations"]
    avg = measures["metrics"]["avg_wpm"]["value"]
    if not avg:
        return []
    fast = max(c["fast_wpm"], avg * c["fast_ratio"])
    return [x for x in measures["pace_segments"] if x["words"] >= c["section_min_words"] and x["wpm"] > fast]


def _opener_word(found: list[dict[str, Any]]) -> str | None:
    opener = next((o for o in found if o["type"] == "repeated_opener"), None)
    match = re.search(r"“([^”]+)”", opener["text"]) if opener else None
    return match.group(1) if match else None


def _texts(key: str, measures: dict[str, Any], r: Rates, found: list[dict[str, Any]],
           cfg: dict[str, Any]) -> tuple[str, str, str, str, str]:
    """(key, area, title, short text, long text) for one recommendation."""
    m = measures["metrics"]
    wpm, pc = m["avg_wpm"]["value"], m["pace_consistency"]["value"]
    if key == "slow_pace":
        return (key, "steady_pace", "Slow your pace", "Aim for 130 to 150 wpm, and pause at each full stop.",
                f"You averaged {wpm} wpm, which is fast for listeners. Aim for 130 to 150: pause at full "
                "stops and slow down for numbers, names and key points.")
    if key == "raise_pace":
        return (key, "steady_pace", "Pick up the pace", "Aim for 130 to 150 wpm by rehearsing until the words flow.",
                f"You averaged {wpm} wpm, which can feel slow. Aim for 130 to 150 by rehearsing until the "
                "wording flows, and keep longer pauses for the ends of ideas.")
    if key == "even_pace":
        return (key, "steady_pace", "Keep an even pace", "Hold one comfortable pace; don’t rush the parts you know best.",
                f"Your pace consistency was {pc}%, so some parts were much faster than others. Rehearse the "
                "faster parts at the speed of the rest, and mark pauses in your notes.")
    if key == "slow_close":
        return (key, "steady_pace", "Slow your close", "Slow down for your final points; listeners remember them most.",
                "Your last section was your fastest. Rehearse the ending at your normal pace and finish with "
                "a pause, so your conclusion lands instead of feeling rushed.")
    if key == "slow_sections":
        sections = _fast_sections(measures, cfg)
        top = max((x["wpm"] for x in sections), default=None)
        part = "One part of your talk" if len(sections) <= 1 else f"{_count(len(sections)).capitalize()} parts of your talk"
        reached = f"reached about {top} wpm" if top else "ran much faster than the rest"
        return (key, "steady_pace", "Slow down in faster sections",
                "Slow down where you speed up; pause before each new point.",
                f"{part} {reached}, against your average of {wpm}. Rehearse those parts at your normal pace, "
                "and pause before moving on.")
    if key == "replace_fillers":
        total, per_min = m["fillers_total"]["value"], m["fillers_total"]["per_min"] or 0
        return (key, "filler_words", "Replace filler words", "Pause silently where you would say “um” or “like”.",
                f"You used {total} filler words, about {per_min:.1f} a minute. When you feel one coming, "
                "close your mouth and pause instead; a short silence sounds more confident.")
    if key == "vary_openers":
        word = _opener_word(found) or "So"
        return (key, "filler_words", "Vary how you start sentences",
                f"Start fewer sentences with “{word}”; begin with the point itself.",
                f"Several sentences in a row started with “{word}”. Try starting with the point itself, or "
                "with a short pause, so each sentence sounds deliberate.")
    if key == "pause_after_ideas":
        return (key, "pausing", "Pause after key ideas", "Pause for a second after each key point.",
                f"You paused between ideas about {r.boundary_pm:.1f} times a minute. A one-second pause after "
                "each key point gives listeners time to take it in and makes you sound in control.")
    if key == "prepare_transitions":
        n = sum(1 for p in measures["events"]["pauses"] if not p["boundary"] and p["d"] > LONG_PAUSE_S)
        many = "pause" if n == 1 else "pauses"
        return (key, "pausing", "Prepare your transitions",
                "Plan how you move between points to avoid long mid-sentence pauses.",
                f"{n} long {many} fell in the middle of sentences, often a sign of searching for words. "
                "Rehearse the link from each point to the next until it comes easily.")
    if key == "vary_voice":
        moved = f"within about {r.pitch_st:.1f} semitones" if r.pitch_st is not None else "only a little"
        return (key, "vocal_variety", "Vary your voice", "Stress key words and let your pitch rise and fall.",
                f"Your pitch moved {moved}, which can sound flat. Stress the key word in each sentence, and "
                "change your volume and pitch between sections.")
    raise KeyError(key)


def _candidates(measures: dict[str, Any], subs: dict[str, int | None], r: Rates, found: list[dict[str, Any]],
                cfg: dict[str, Any]) -> list[tuple[str, str, str, str, str]]:
    """Every trigger that fired, in the spec's order (the first of an area wins)."""
    rec = cfg["recommendations"]
    m = measures["metrics"]
    wpm, pc = m["avg_wpm"]["value"], m["pace_consistency"]["value"]
    segments = measures["pace_segments"]
    fastest = measures.get("pace_fastest_segment")
    fired = [
        ("slow_pace", wpm is not None and wpm > rec["fast_wpm"]),
        ("raise_pace", wpm is not None and wpm < rec["slow_wpm"]),
        ("even_pace", pc is not None and pc < rec["consistency_below"]),
        ("slow_close", pc is not None and fastest is not None and len(segments) >= 3 and fastest == len(segments) - 1),
        ("slow_sections", bool(_fast_sections(measures, cfg))),
        ("replace_fillers", subs.get("fluency") is not None and subs["fluency"] < rec["fluency_below"]),
        ("vary_openers", _opener_word(found) is not None),
        ("pause_after_ideas", r.minutes > 0 and r.boundary_pm < rec["boundary_per_min_below"]),
        ("prepare_transitions", r.minutes > 0 and r.long_mid_pm >= rec["long_mid_per_min"]),
        ("vary_voice", subs.get("vocal_variety") is not None and subs["vocal_variety"] < rec["vocal_variety_below"]),
    ]
    return [_texts(key, measures, r, found, cfg) for key, ok in fired if ok]


# The recommendation an observation points to, for the fallback below.
OBSERVATION_RECOMMENDATION = {
    "fast_section": "slow_sections", "slow_section": "raise_pace", "filler_cluster": "replace_fillers",
    "repeated_opener": "vary_openers", "hesitation_pause": "prepare_transitions", "monotone_stretch": "vary_voice",
    "repetition": "replace_fillers",
}


def _from_observation(measures: dict[str, Any], r: Rates, found: list[dict[str, Any]],
                      cfg: dict[str, Any]) -> list[tuple[str, str, str, str, str]]:
    """One recommendation from the top observation of severity 2 or more, when no trigger fired."""
    floor = cfg["recommendations"]["from_observation_severity"]
    ranked = sorted((o for o in found if o["severity"] >= floor and not o["positive"]
                     and o["type"] in OBSERVATION_RECOMMENDATION),
                    key=lambda o: (-o["severity"], -o.get("_effect", 0), o["t"]))
    return [_texts(OBSERVATION_RECOMMENDATION[ranked[0]["type"]], measures, r, found, cfg)] if ranked else []


def recommendations(measures: dict[str, Any], subs: dict[str, int | None], r: Rates, found: list[dict[str, Any]],
                    ctx: Context | None = None, cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Ranked by (100 - the area's subscore) x its weight; one per focus area; the top 3. With none,
    the top observation of severity 2 or more still gives one, so a talk with a clear
    problem never reads "no changes to suggest"."""
    cfg = cfg or load_config()
    ctx = ctx or Context()
    weights = cfg["weights"]
    ranked: dict[str, tuple[float, tuple[str, str, str, str, str]]] = {}
    for cand in _candidates(measures, subs, r, found, cfg):
        sub = subs.get(AREA_SUBSCORE[cand[1]])
        if sub is None or cand[1] in ranked:
            continue
        ranked[cand[1]] = ((100 - sub) * weights[AREA_SUBSCORE[cand[1]]], cand)
    top = [cand for _, cand in sorted(ranked.values(), key=lambda x: -x[0])[:cfg["recommendations"]["count"]]]
    if not top:
        top = _from_observation(measures, r, found, cfg)
    return [{"title": title, "text": short if ctx.concise_cues else long, "text_short": short, "text_long": long,
             "area": area, "trigger": key, "exercises": exercises_for(key, area, ctx, cfg)}
            for key, area, title, short, long in top]
