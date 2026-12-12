"""The speech result (spec 6.13, ``speech-result-1``), saved in
``analysis_results.metrics``. Module 8 reads status, score, subscores and
quality.confidence; the report reads everything.

Beyond the contract's fields it keeps what the report's timeline needs (the
timestamped events and voice windows), the certain/likely split per filler,
and three plain numbers Module 2's coaching reads from the latest result
(``wpm``, ``filler_per_min``, ``pause_ratio``; see
``app.services.content.coaching.METRIC_RULES``).
"""

from __future__ import annotations

from typing import Any

from analysis import feedback, score
from analysis.quality import Quality
from analysis.transcript import Transcript

SCHEMA = "speech-result-1"


def build(transcript: Transcript, quality: Quality, measures: dict[str, Any], voice: dict[str, Any] | None,
          ctx: feedback.Context | None = None, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or score.load_config()
    rates = score.Rates.from_measures(measures, voice)
    subs = score.subscores(rates, cfg)
    total = score.total(subs, cfg)
    found = feedback.find_observations(measures, voice, transcript.words, cfg)
    metrics = {**measures["metrics"], **((voice or {}).get("metrics") or {})}
    continuity = measures["metrics"]["speech_continuity"]["value"]
    return {
        "schema": SCHEMA,
        "scoring_version": cfg["version"],
        "status": "ok",
        "unavailable_reason": None,
        "duration_s": transcript.duration_s,
        "speaking_span_s": measures["speaking_span_s"],
        "quality": quality.to_dict(),
        "metrics": metrics,
        "fillers_by_word": measures["fillers_by_word"],
        "fillers_by_word_split": measures["fillers_by_word_split"],
        "pace_segments": measures["pace_segments"],
        "pace_fastest_segment": measures["pace_fastest_segment"],
        "pace_reading": measures["pace_reading"],
        "subscores": subs,
        "score": total,
        "summary": feedback.summary(subs, measures, rates, cfg),
        "strengths": feedback.strengths(subs, measures, cfg),
        "observations": feedback.select(found, cfg["observations"]["max_shown"]),
        "recommendations": feedback.recommendations(measures, subs, rates, found, ctx, cfg),  # all findings
        "events": measures["events"],
        "voice": {k: (voice or {}).get(k) for k in ("pitch_median_hz", "loudness_median_db", "voiced_frames",
                                                     "windows")},
        "wpm": metrics["avg_wpm"]["value"],
        "filler_per_min": measures["metrics"]["fillers_total"]["per_min"],
        "pause_ratio": round(1 - continuity / 100, 3) if continuity is not None else None,
    }
