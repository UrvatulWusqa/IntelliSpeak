"""Coaching: focus areas and exercises (spec 6.9, FR2.6).

Focus areas come from the user's profile until a session has been analysed,
then from the latest performance results. They are stored with a hash of the
inputs, so ``GET /coaching`` only re-ranks (and assigns exercises) when those
inputs change; visiting the page never reshuffles anything. Exercises come
from the fixed, team-reviewed catalogue: no AI and no quota.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any

from app.api.errors import AppError
from app.services.supabase_gateway import JobRefused, SupabaseUnavailable

logger = logging.getLogger(__name__)

# Catalogue order (also the tie-break order everywhere below).
AREAS = (
    "steady_pace", "filler_words", "pausing", "vocal_variety", "confident_openings",
    "eye_contact", "gestures", "posture", "content_structure", "audience_engagement",
)
AREA_NAMES = {
    "steady_pace": "Keeping a steady pace",
    "filler_words": "Replacing filler words",
    "pausing": "Using pauses",
    "vocal_variety": "Varying your voice",
    "confident_openings": "Confident openings",
    "eye_contact": "Making eye contact",
    "gestures": "Using gestures",
    "posture": "Standing with good posture",
    "content_structure": "Structuring your content",
    "audience_engagement": "Engaging your audience",
}
MAX_AREAS = 3
SKILL_LEVELS = ("beginner", "intermediate", "advanced")

# Profile feedback categories (profiles.presentation_goals), in fixed order, with
# their areas in order of preference.
CATEGORY_AREAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pacing_and_pauses", ("steady_pace", "pausing")),
    ("speech_delivery", ("filler_words", "vocal_variety")),
    ("body_language", ("gestures", "posture", "eye_contact")),
    ("content_clarity", ("content_structure",)),
    ("audience_engagement", ("audience_engagement",)),
)
# Real-time alert switches and the area each one points to.
ALERT_AREAS: tuple[tuple[str, str], ...] = (
    ("alert_pace", "steady_pace"),
    ("alert_filler_words", "filler_words"),
    ("alert_pauses", "pausing"),
)
DEFAULTS = ("steady_pace", "filler_words", "confident_openings")
BEGINNER_DEFAULTS = ("confident_openings", "steady_pace", "filler_words")

# Bump when the ranking rules change, so stored rankings are recomputed once.
RULES_VERSION = 1


@dataclass(frozen=True)
class ProfileSignals:
    skill_level: str = "beginner"
    categories: frozenset[str] = frozenset()
    alerts: frozenset[str] = frozenset()      # area keys whose alert switch is on

    @classmethod
    def from_profile(cls, row: dict[str, Any] | None) -> "ProfileSignals":
        row = row or {}
        level = row.get("skill_level") if row.get("skill_level") in SKILL_LEVELS else "beginner"
        known = {c for c, _ in CATEGORY_AREAS}
        categories = frozenset(c for c in (row.get("presentation_goals") or []) if c in known)
        alerts = frozenset(area for column, area in ALERT_AREAS if row.get(column))
        return cls(level, categories, alerts)

    def key(self) -> list[str]:
        return sorted([f"category:{c}" for c in self.categories] + [f"alert:{a}" for a in self.alerts])


def areas_from_profile(signals: ProfileSignals) -> list[str]:
    """Up to 3 ranked areas (spec 6.9):

    1. Each selected category's first area (categories in fixed order), then their
       second areas, then their third, skipping repeats. Within one step, areas
       whose alert switch is on come first.
    2. Areas with their alert on that are still missing.
    3. The defaults: steady_pace, filler_words, confident_openings; a beginner with
       no categories and no alerts gets confident_openings first.
    """
    chosen: list[str] = []

    def add(area: str) -> None:
        if area not in chosen and len(chosen) < MAX_AREAS:
            chosen.append(area)

    selected = [areas for category, areas in CATEGORY_AREAS if category in signals.categories]
    for step in range(max((len(a) for a in selected), default=0)):
        at_step = [areas[step] for areas in selected if len(areas) > step]
        for area in sorted(at_step, key=lambda a: a not in signals.alerts):   # stable: alerts first
            add(area)
    for _, area in ALERT_AREAS:
        if area in signals.alerts:
            add(area)
    nothing_set = not signals.categories and not signals.alerts
    for area in BEGINNER_DEFAULTS if nothing_set and signals.skill_level == "beginner" else DEFAULTS:
        add(area)
    return chosen


# -- From analysed sessions (filled by Module 8) ---------------------------------

@dataclass(frozen=True)
class PerformanceSnapshot:
    """The interface Module 8 fills (spec 6.9). Scores are 0 to 100."""
    session_id: str
    created_at: str
    scores: dict[str, float] = field(default_factory=dict)     # speech, body, face, content
    metrics: dict[str, float] = field(default_factory=dict)    # wpm, filler_per_min, pause_ratio, ...


# analysis_results.module -> snapshot score key
MODULE_SCORES = {"speech": "speech", "body_language": "body", "facial": "face", "content": "content"}
# Which score each area is judged by.
AREA_SCORE = {
    "steady_pace": "speech", "filler_words": "speech", "pausing": "speech", "vocal_variety": "speech",
    "confident_openings": "speech", "eye_contact": "face", "gestures": "body", "posture": "body",
    "content_structure": "content", "audience_engagement": "face",
}
# A metric outside its healthy range marks its area as a priority.
METRIC_RULES: tuple[tuple[str, str, float, float], ...] = (
    ("wpm", "steady_pace", 120, 160),
    ("filler_per_min", "filler_words", 0, 3),
    ("pause_ratio", "pausing", 0.05, 0.25),
    ("posture_consistency", "posture", 0.7, 1.0),
    ("camera_facing_ratio", "eye_contact", 0.6, 1.0),
)
METRIC_PENALTY = 20
GOOD_SCORE = 70


def area_scores(snapshot: PerformanceSnapshot) -> dict[str, float]:
    """Each area's score from its category score, 20 lower when its metric is out of range."""
    scores = {area: float(snapshot.scores[key]) for area, key in AREA_SCORE.items() if key in snapshot.scores}
    for metric, area, low, high in METRIC_RULES:
        value = snapshot.metrics.get(metric)
        if area in scores and isinstance(value, (int, float)) and not low <= value <= high:
            scores[area] -= METRIC_PENALTY
    return scores


def areas_from_snapshot(snapshot: PerformanceSnapshot) -> list[str]:
    """Lowest scores first; areas at 70 or more are skipped; the defaults fill to 3."""
    scores = area_scores(snapshot)
    weak = sorted((a for a, s in scores.items() if s < GOOD_SCORE), key=lambda a: (scores[a], AREAS.index(a)))
    chosen = weak[:MAX_AREAS]
    for area in DEFAULTS:
        if len(chosen) < MAX_AREAS and area not in chosen:
            chosen.append(area)
    return chosen


def snapshot_from_results(rows: list[dict[str, Any]]) -> PerformanceSnapshot | None:
    """The latest session's completed analysis results (rows newest first) as a snapshot."""
    rows = [r for r in rows if r.get("module") in MODULE_SCORES and r.get("session_id")]
    if not rows:
        return None
    session = rows[0]["session_id"]
    scores: dict[str, float] = {}
    metrics: dict[str, float] = {}
    for row in rows:
        if row["session_id"] != session:
            continue
        if isinstance(row.get("score"), (int, float, str)) and row.get("score") is not None:
            try:
                scores[MODULE_SCORES[row["module"]]] = float(row["score"])
            except ValueError:
                pass
        for key, value in (row.get("metrics") or {}).items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                metrics[key] = float(value)
    if not scores:
        return None
    return PerformanceSnapshot(str(session), str(rows[0].get("created_at") or ""), scores, metrics)


# -- The API ------------------------------------------------------------------

def input_hash(source: str, level: str, signals: list[str]) -> str:
    raw = json.dumps({"v": RULES_VERSION, "source": source, "level": level, "signals": sorted(signals)})
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Ranking:
    source: str
    areas: list[str]
    level: str
    hash: str


async def _ranking(store, user_id: str) -> Ranking:
    signals = ProfileSignals.from_profile(await store.coaching_profile(user_id))
    snapshot = snapshot_from_results(await store.latest_analysis(user_id))
    if snapshot is not None:
        areas = areas_from_snapshot(snapshot)
        return Ranking("analysis", areas, signals.skill_level,
                       input_hash("analysis", signals.skill_level, [f"session:{snapshot.session_id}"]))
    return Ranking("profile", areas_from_profile(signals), signals.skill_level,
                   input_hash("profile", signals.skill_level, signals.key()))


def _exercise(row: dict[str, Any]) -> dict[str, Any]:
    catalog = row.get("exercise_catalog") or {}
    return {
        "id": row["exercise_id"], "title": catalog.get("title") or row["exercise_id"],
        "instructions": catalog.get("instructions") or "", "category": catalog.get("category") or "voice",
        "completed": row.get("completed_at") is not None,
    }


def _order(row: dict[str, Any]) -> tuple:
    return ((row.get("exercise_catalog") or {}).get("sort_order") or 0, row["exercise_id"])


async def _areas(store, user_id: str, areas: list[str], level: str) -> list[dict[str, Any]]:
    assigned = await store.user_exercises(user_id)
    catalog = await store.catalog_ids(areas, level) if areas else []
    taken = {row["exercise_id"] for row in assigned}
    out = []
    for rank, area in enumerate(areas, start=1):
        rows = sorted((r for r in assigned if r.get("focus_area") == area), key=_order)
        out.append({
            "key": area, "name": AREA_NAMES[area], "rank": rank,
            "exercises": [_exercise(r) for r in rows],
            "more_available": any(c["focus_area"] == area and c["id"] not in taken for c in catalog),
        })
    return out


async def get_coaching(store, *, user_id: str) -> dict[str, Any]:
    """GET /coaching: re-ranks and assigns only when the inputs changed since the last run."""
    try:
        ranking = await _ranking(store, user_id)
        stored = await store.focus_areas(user_id)
        if stored and all(row.get("input_hash") == ranking.hash for row in stored):
            areas = [row["area"] for row in sorted(stored, key=lambda r: r["rank"]) if row["area"] in AREA_NAMES]
            source = stored[0].get("source") or ranking.source
        else:
            await store.save_focus_areas(user_id, ranking.areas, ranking.source, ranking.hash, ranking.level)
            areas, source = ranking.areas, ranking.source
            logger.info("Focus areas updated: user=%s source=%s", user_id, source)
        return {"source": source, "focus_areas": await _areas(store, user_id, areas, ranking.level)}
    except (SupabaseUnavailable, JobRefused) as exc:
        logger.error("Coaching could not be loaded: %s", exc)
        raise AppError(503, "service_unavailable") from exc


MORE_REFUSED = {
    "not_found": (404, "not_found", "That isn't one of your focus areas."),
    "invalid_state": (409, "invalid_state", "Finish this area's exercises first."),
    "no_more_exercises": (409, "no_more_exercises", None),
}


async def assign_more(store, *, user_id: str, area: str) -> dict[str, Any]:
    """POST /coaching/{area}/more: the next 3 exercises once every assigned one is done."""
    if area not in AREA_NAMES:
        raise AppError(404, "not_found", MORE_REFUSED["not_found"][2])
    try:
        level = ProfileSignals.from_profile(await store.coaching_profile(user_id)).skill_level
        await store.assign_more_exercises(user_id, area, level)
        stored = await store.focus_areas(user_id)
        areas = [row["area"] for row in sorted(stored, key=lambda r: r["rank"])]
        [result] = [a for a in await _areas(store, user_id, areas, level) if a["key"] == area]
        return result
    except JobRefused as exc:
        status, code, detail = MORE_REFUSED.get(exc.code, (409, "invalid_state", None))
        raise AppError(status, code, detail) from exc
    except (SupabaseUnavailable, ValueError) as exc:
        logger.error("Could not assign more exercises: %s", exc)
        raise AppError(503, "service_unavailable") from exc
