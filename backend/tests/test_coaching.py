"""Focus areas and exercise assignment (spec 6.9, 10.2 Coaching row)."""

import pytest
from fastapi.testclient import TestClient

from app.api import content_routes
from app.core import config
from app.core.auth import AuthenticatedUser, get_current_user
from app.services.content import coaching
from app.services.content.coaching import (
    PerformanceSnapshot, ProfileSignals, areas_from_profile, areas_from_snapshot, snapshot_from_results,
)
from app.services.supabase_gateway import JobRefused, SupabaseUnavailable

USER = "11111111-1111-1111-1111-111111111111"


def areas(categories=(), alerts=(), level="intermediate"):
    return areas_from_profile(ProfileSignals(level, frozenset(categories), frozenset(alerts)))


# -- Profile rules ----------------------------------------------------------------

@pytest.mark.parametrize("category, expected", [
    ("pacing_and_pauses", ["steady_pace", "pausing", "filler_words"]),
    ("speech_delivery", ["filler_words", "vocal_variety", "steady_pace"]),
    ("body_language", ["gestures", "posture", "eye_contact"]),
    ("content_clarity", ["content_structure", "steady_pace", "filler_words"]),
    ("audience_engagement", ["audience_engagement", "steady_pace", "filler_words"]),
])
def test_each_category_gives_its_areas_then_the_defaults(category, expected):
    assert areas([category]) == expected


def test_first_areas_of_every_category_come_before_second_areas():
    # Fixed category order, step by step: first areas, then second areas.
    assert areas(["audience_engagement", "body_language", "pacing_and_pauses"]) == \
        ["steady_pace", "gestures", "audience_engagement"]
    assert areas(["pacing_and_pauses", "content_clarity"]) == ["steady_pace", "content_structure", "pausing"]


def test_repeats_are_skipped():
    # speech_delivery's filler_words and the filler alert, pacing's steady_pace and the defaults.
    assert areas(["pacing_and_pauses", "speech_delivery"], alerts=["filler_words"]) == \
        ["filler_words", "steady_pace", "pausing"]
    assert len(set(areas(["pacing_and_pauses"], alerts=["steady_pace", "pausing"]))) == 3


def test_an_alert_ranks_its_area_first_within_a_step():
    assert areas(["pacing_and_pauses", "speech_delivery"]) == ["steady_pace", "filler_words", "pausing"]
    assert areas(["pacing_and_pauses", "speech_delivery"], alerts=["filler_words"]) == \
        ["filler_words", "steady_pace", "pausing"]
    # At the second step: pausing's alert puts it before vocal_variety.
    assert areas(["content_clarity", "speech_delivery"], alerts=["pausing"]) == \
        ["filler_words", "content_structure", "vocal_variety"]
    assert areas(["pacing_and_pauses", "speech_delivery", "content_clarity"], alerts=["pausing"])[:3] == \
        ["steady_pace", "filler_words", "content_structure"]


def test_alerts_fill_the_gaps_after_the_categories():
    assert areas(["content_clarity"], alerts=["pausing"]) == ["content_structure", "pausing", "steady_pace"]
    assert areas(alerts=["pausing", "filler_words"]) == ["filler_words", "pausing", "steady_pace"]
    # Categories already gave 3: an alert doesn't push one out.
    assert areas(["body_language"], alerts=["steady_pace"]) == ["gestures", "posture", "eye_contact"]


def test_defaults_fill_to_three():
    assert areas() == ["steady_pace", "filler_words", "confident_openings"]
    assert areas(level="advanced") == ["steady_pace", "filler_words", "confident_openings"]


def test_a_beginner_with_nothing_set_starts_with_confident_openings():
    assert areas(level="beginner") == ["confident_openings", "steady_pace", "filler_words"]
    # Any category or alert means the usual defaults.
    assert areas(["content_clarity"], level="beginner") == ["content_structure", "steady_pace", "filler_words"]
    assert areas(alerts=["pausing"], level="beginner") == ["pausing", "steady_pace", "filler_words"]


def test_profile_rows_become_signals():
    signals = ProfileSignals.from_profile({
        "skill_level": "advanced", "presentation_goals": ["body_language", "made_up"],
        "alert_pace": True, "alert_filler_words": False, "alert_pauses": True,
    })
    assert signals == ProfileSignals("advanced", frozenset({"body_language"}), frozenset({"steady_pace", "pausing"}))
    assert ProfileSignals.from_profile(None) == ProfileSignals()
    assert ProfileSignals.from_profile({"skill_level": "expert"}).skill_level == "beginner"


# -- From analysed sessions ------------------------------------------------------------

def test_analysis_picks_the_lowest_scores_and_skips_good_ones():
    snap = PerformanceSnapshot("s1", "2026-12-05", scores={"speech": 80, "body": 55, "face": 65, "content": 90})
    # body: gestures, posture (55); face: eye_contact, audience_engagement (65); speech is good.
    assert areas_from_snapshot(snap) == ["gestures", "posture", "eye_contact"]


def test_metrics_out_of_range_make_an_area_a_priority():
    snap = PerformanceSnapshot("s1", "", scores={"speech": 80, "body": 75, "face": 90, "content": 90},
                               metrics={"wpm": 185, "filler_per_min": 1.0, "posture_consistency": 0.5})
    # wpm 185 → steady_pace 60; posture 0.5 → posture 55; everything else is 70 or more.
    assert areas_from_snapshot(snap) == ["posture", "steady_pace", "filler_words"]


def test_good_results_everywhere_fall_back_to_the_defaults():
    snap = PerformanceSnapshot("s1", "", scores={"speech": 90, "body": 90, "face": 90, "content": 90})
    assert areas_from_snapshot(snap) == ["steady_pace", "filler_words", "confident_openings"]


def test_snapshot_uses_only_the_latest_session():
    rows = [
        {"session_id": "new", "module": "speech", "score": "62.5", "metrics": {"wpm": 170, "note": "x"},
         "created_at": "2026-12-05"},
        {"session_id": "new", "module": "facial", "score": 71, "metrics": {"camera_facing_ratio": 0.4}},
        {"session_id": "old", "module": "body_language", "score": 10, "metrics": {}},
    ]
    snap = snapshot_from_results(rows)
    assert (snap.session_id, snap.scores) == ("new", {"speech": 62.5, "face": 71.0})
    assert snap.metrics == {"wpm": 170.0, "camera_facing_ratio": 0.4}
    assert snapshot_from_results([]) is None
    assert snapshot_from_results([{"session_id": "s", "module": "overall", "score": 50}]) is None


def test_the_hash_ignores_signal_order_but_not_level_or_source():
    h = coaching.input_hash("profile", "beginner", ["b", "a"])
    assert h == coaching.input_hash("profile", "beginner", ["a", "b"])
    assert h != coaching.input_hash("profile", "advanced", ["a", "b"])
    assert h != coaching.input_hash("analysis", "beginner", ["a", "b"])


# -- The routes ----------------------------------------------------------------------------

CATALOG = {area: [{"id": f"{area.replace('_', '-')}-{i}", "focus_area": area, "sort_order": i,
                   "levels": ["beginner", "intermediate", "advanced"] if i != 2 else ["advanced"]}
                  for i in range(1, 7)] for area in coaching.AREAS}


class Store:
    """In-memory stand-in for the coaching tables and the two database functions."""

    def __init__(self):
        self.profile = {"skill_level": "intermediate", "presentation_goals": [], "alert_pace": False,
                        "alert_filler_words": False, "alert_pauses": False}
        self.analysis = []
        self.areas = []           # [{area, rank, source, input_hash}]
        self.assigned = {}        # exercise_id -> row
        self.saves = 0
        self.down = False

    async def coaching_profile(self, user_id):
        if self.down:
            raise SupabaseUnavailable("down")
        return self.profile

    async def latest_analysis(self, user_id):
        return self.analysis

    async def focus_areas(self, user_id):
        return [dict(r) for r in self.areas]

    def _assign(self, area, level, count):
        rows = [c for c in CATALOG[area] if level in c["levels"] and c["id"] not in self.assigned][:count]
        for c in rows:
            self.assigned[c["id"]] = {"exercise_id": c["id"], "focus_area": area, "assigned_at": "t",
                                      "completed_at": None,
                                      "exercise_catalog": {"title": f"Title {c['id']}", "instructions": "Do it.",
                                                           "category": "voice", "sort_order": c["sort_order"]}}
        return len(rows)

    async def save_focus_areas(self, user_id, areas, source, input_hash, level):
        self.saves += 1
        self.areas = [{"area": a, "rank": i, "source": source, "input_hash": input_hash}
                      for i, a in enumerate(areas, 1)]
        for area in areas:
            if not any(r["focus_area"] == area for r in self.assigned.values()):
                self._assign(area, level, 3)

    async def user_exercises(self, user_id):
        return [dict(r) for r in self.assigned.values()]

    async def catalog_ids(self, areas, level):
        return [{"id": c["id"], "focus_area": a} for a in areas for c in CATALOG[a] if level in c["levels"]]

    async def assign_more_exercises(self, user_id, area, level):
        if area not in [r["area"] for r in self.areas]:
            raise JobRefused("not_found")
        if any(r["focus_area"] == area and r["completed_at"] is None for r in self.assigned.values()):
            raise JobRefused("invalid_state")
        added = self._assign(area, level, 3)
        if not added:
            raise JobRefused("no_more_exercises")
        return added

    def tick(self, area):
        for row in self.assigned.values():
            if row["focus_area"] == area:
                row["completed_at"] = "2026-12-05T10:00:00Z"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    config.get_settings.cache_clear()
    from app.main import create_app

    store = Store()
    app = create_app()
    user = AuthenticatedUser(id=USER, email="student@example.com", role="authenticated", claims={})
    app.dependency_overrides[content_routes.get_content_store] = lambda: store
    app.dependency_overrides[get_current_user] = lambda: user
    monkeypatch.setattr("app.core.auth.verify_supabase_token", lambda token, settings=None: user)
    yield TestClient(app, headers={"Authorization": "Bearer test-token"}), store
    config.get_settings.cache_clear()


def test_first_visit_ranks_from_the_profile_and_assigns_three_each(api):
    client, store = api
    store.profile["presentation_goals"] = ["speech_delivery"]
    res = client.get("/api/content/coaching")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["source"] == "profile"
    assert [(a["key"], a["rank"], a["name"]) for a in body["focus_areas"]] == [
        ("filler_words", 1, "Replacing filler words"), ("vocal_variety", 2, "Varying your voice"),
        ("steady_pace", 3, "Keeping a steady pace")]
    first = body["focus_areas"][0]
    # Sort order 2 is advanced-only, so an intermediate user gets 1, 3 and 4.
    assert [e["id"] for e in first["exercises"]] == ["filler-words-1", "filler-words-3", "filler-words-4"]
    assert first["exercises"][0] == {"id": "filler-words-1", "title": "Title filler-words-1",
                                     "instructions": "Do it.", "category": "voice", "completed": False}
    assert first["more_available"] is True


def test_unchanged_inputs_never_reshuffle(api):
    client, store = api
    client.get("/api/content/coaching")
    client.get("/api/content/coaching")
    assert store.saves == 1


def test_a_profile_change_re_ranks_and_keeps_earlier_exercises(api):
    client, store = api
    client.get("/api/content/coaching")                 # defaults: steady_pace, filler_words, confident_openings
    store.tick("confident_openings")
    store.profile["presentation_goals"] = ["body_language"]
    body = client.get("/api/content/coaching").json()
    assert store.saves == 2
    assert [a["key"] for a in body["focus_areas"]] == ["gestures", "posture", "eye_contact"]
    # The dropped area's exercises (and ticks) are kept, just not shown.
    assert sum(1 for r in store.assigned.values() if r["focus_area"] == "confident_openings"
               and r["completed_at"]) == 3
    store.profile["presentation_goals"] = []
    body = client.get("/api/content/coaching").json()
    confident = next(a for a in body["focus_areas"] if a["key"] == "confident_openings")
    assert all(e["completed"] for e in confident["exercises"])      # back, ticks intact


def test_a_skill_level_change_counts_as_a_change(api):
    client, store = api
    client.get("/api/content/coaching")
    store.profile["skill_level"] = "advanced"
    client.get("/api/content/coaching")
    assert store.saves == 2


def test_an_analysed_session_takes_over_from_the_profile(api):
    client, store = api
    client.get("/api/content/coaching")
    store.analysis = [{"session_id": "s1", "module": "body_language", "score": 40, "metrics": {}},
                      {"session_id": "s1", "module": "speech", "score": 90, "metrics": {}}]
    body = client.get("/api/content/coaching").json()
    assert body["source"] == "analysis"
    assert [a["key"] for a in body["focus_areas"]] == ["gestures", "posture", "steady_pace"]


def test_get_three_more_only_after_the_area_is_done(api):
    client, store = api
    client.get("/api/content/coaching")
    res = client.post("/api/content/coaching/steady_pace/more")
    assert (res.status_code, res.json()["code"]) == (409, "invalid_state")
    store.tick("steady_pace")
    res = client.post("/api/content/coaching/steady_pace/more")
    assert res.status_code == 200, res.text
    area = res.json()
    assert area["key"] == "steady_pace" and len(area["exercises"]) == 5   # 3 done + the last 2 at this level
    assert area["more_available"] is False
    store.tick("steady_pace")
    res = client.post("/api/content/coaching/steady_pace/more")
    assert (res.status_code, res.json()["code"]) == (409, "no_more_exercises")


def test_get_three_more_for_an_area_that_is_not_yours_is_404(api):
    client, store = api
    client.get("/api/content/coaching")
    assert client.post("/api/content/coaching/posture/more").status_code == 404
    assert client.post("/api/content/coaching/not_an_area/more").status_code == 404


def test_database_down_is_503(api):
    client, store = api
    store.down = True
    res = client.get("/api/content/coaching")
    assert (res.status_code, res.json()["code"]) == (503, "service_unavailable")


def test_coaching_needs_a_signed_in_user(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    config.get_settings.cache_clear()
    from app.main import create_app
    assert TestClient(create_app()).get("/api/content/coaching").status_code == 401
    config.get_settings.cache_clear()
