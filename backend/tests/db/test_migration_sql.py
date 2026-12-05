"""The Module 2 migration: catalogue, triggers, functions, RLS and storage (spec 4)."""

import json
import re
from pathlib import Path

import psycopg
import pytest
from psycopg.errors import CheckViolation, ForeignKeyViolation, InsufficientPrivilege

from app.services.content.timing import est_seconds

pytestmark = pytest.mark.db

CASES = json.loads((Path(__file__).resolve().parents[3] / "shared" / "timing-cases.json").read_text("utf-8"))
AREAS = [
    "steady_pace", "filler_words", "pausing", "vocal_variety", "confident_openings",
    "eye_contact", "gestures", "posture", "content_structure", "audience_engagement",
]


def words(n):
    return " ".join(["word"] * n)


# -- Setup ----------------------------------------------------------------------


def test_buckets_and_realtime(db):
    buckets = {row[0]: row[1:] for row in db.all(
        "select id, public, file_size_limit, allowed_mime_types from storage.buckets")}
    assert buckets["presentation-uploads"][:2] == (False, 25 * 1024 * 1024)
    assert "application/vnd.openxmlformats-officedocument.presentationml.presentation" in buckets["presentation-uploads"][2]
    assert buckets["slide-images"] == (False, 5 * 1024 * 1024, ["image/png"])
    assert db.one("select count(*) from pg_publication_tables "
                  "where pubname = 'supabase_realtime' and tablename = 'presentations'") == 1


def test_notifications_accept_the_content_job_kinds(db):
    user = db.new_user()
    for kind in ("content_ready", "content_failed", "report_ready"):
        db.conn.execute("insert into public.notifications (user_id, kind, title) values (%s, %s, 'x')", (user, kind))
    with pytest.raises(CheckViolation):
        db.conn.execute("insert into public.notifications (user_id, kind, title) values (%s, 'bogus', 'x')", (user,))


# -- Exercise catalogue ---------------------------------------------------------


def test_catalogue_has_six_per_area_and_four_per_level(db):
    assert db.one("select count(*) from public.exercise_catalog where active") == 60
    per_area = dict(db.all("select focus_area, count(*) from public.exercise_catalog group by 1"))
    assert per_area == {area: 6 for area in AREAS}
    for level in ("beginner", "intermediate", "advanced"):
        counts = dict(db.all(
            "select focus_area, count(*) from public.exercise_catalog where %s = any (skill_levels) group by 1",
            (level,)))
        assert all(counts.get(area, 0) >= 4 for area in AREAS), (level, counts)


def test_mockup_exercises_come_first(db):
    expected = {
        "steady_pace": ["Pace ladder", "Mark your pauses", "One-minute word count"],
        "filler_words": ["Pause instead of “um”", "Filler-free minute", "Slow first sentence"],
        "confident_openings": ["Write three openings", "Eyes on the camera", "Breathe before you begin"],
    }
    for area, titles in expected.items():
        got = [row[0] for row in db.all(
            "select title from public.exercise_catalog where focus_area = %s and 'beginner' = any (skill_levels) "
            "order by sort_order limit 3", (area,))]
        assert got == titles


def test_instructions_are_one_or_two_sentences(db):
    for ex_id, text in db.all("select id, instructions from public.exercise_catalog"):
        sentences = re.findall(r"[.?!]”?(?:\s|$)", text)
        assert 1 <= len(sentences) <= 2, ex_id


# -- Slide triggers ---------------------------------------------------------------


def test_word_count_matches_the_shared_cases(db):
    user = db.new_user()
    slide = db.new_slide(user, db.new_presentation(user), 1)
    for case in CASES["word_count"]:
        got = db.one("update public.presentation_slides set script = %s where id = %s returning word_count",
                     (case["text"], slide))
        assert got == case["words"], case


def test_totals_follow_inserts_updates_and_deletes(db):
    user = db.new_user()
    deck = db.new_presentation(user)
    totals = "select slide_count, est_seconds from public.presentations where id = %s"
    assert db.one(totals, (deck,)) == (0, 0)

    db.new_slide(user, deck, 1, script=words(140))
    second = db.new_slide(user, deck, 2, script=words(70))
    db.new_slide(user, deck, 3)
    assert db.one(totals, (deck,)) == (3, est_seconds(210))

    db.conn.execute("update public.presentation_slides set script = %s where id = %s", (words(71), second))
    assert db.one(totals, (deck,)) == (3, est_seconds(211))

    db.conn.execute("delete from public.presentation_slides where id = %s", (second,))
    assert db.one(totals, (deck,)) == (2, est_seconds(140))


def test_est_seconds_rounds_the_deck_total_not_each_slide(db):
    # Rounded per slide this would be 0 + 3 + 5 = 8 s; the deck's 20 words are 9 s.
    user = db.new_user()
    deck = db.new_presentation(user)
    for position, count in enumerate([1, 7, 12], start=1):
        db.new_slide(user, deck, position, script=words(count))
    assert db.one("select est_seconds from public.presentations where id = %s", (deck,)) == est_seconds(20)


def test_browser_edits_update_totals_it_cannot_write(db):
    user = db.new_user()
    deck = db.new_presentation(user)
    with db.as_user(user):
        db.conn.execute(
            "insert into public.presentation_slides (presentation_id, user_id, position, script) values (%s, %s, 1, %s)",
            (deck, user, words(280)))
    assert db.one("select slide_count, est_seconds from public.presentations where id = %s", (deck,)) == (1, 120)


# -- reorder_slides -----------------------------------------------------------------


def make_deck(db, user, n=3):
    deck = db.new_presentation(user)
    return deck, [db.new_slide(user, deck, i + 1, title=f"Slide {i + 1}") for i in range(n)]


def test_reorder_slides_swaps_positions_in_one_call(db):
    user = db.new_user()
    deck, slides = make_deck(db, user)
    with db.as_user(user):
        db.conn.execute("select public.reorder_slides(%s, %s::uuid[])", (deck, slides[::-1]))
    order = [row[0] for row in db.all(
        "select title from public.presentation_slides where presentation_id = %s order by position", (deck,))]
    assert order == ["Slide 3", "Slide 2", "Slide 1"]


@pytest.mark.parametrize("change", ["missing", "duplicate", "foreign"])
def test_reorder_slides_needs_exactly_the_decks_slides(db, change):
    user = db.new_user()
    deck, slides = make_deck(db, user)
    other = make_deck(db, user)[1][0]
    ordered = {"missing": slides[:2], "duplicate": [slides[0], slides[0], slides[1]],
               "foreign": [slides[0], slides[1], other]}[change]
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        with db.as_user(user):
            db.conn.execute("select public.reorder_slides(%s, %s::uuid[])", (deck, ordered))


def test_reorder_slides_on_someone_elses_deck_is_not_found(db):
    owner, intruder = db.new_user(), db.new_user()
    deck, slides = make_deck(db, owner)
    with pytest.raises(psycopg.errors.NoDataFound):
        with db.as_user(intruder):
            db.conn.execute("select public.reorder_slides(%s, %s::uuid[])", (deck, slides[::-1]))


# -- Slide content checks -------------------------------------------------------------


@pytest.mark.parametrize(
    "layout, data, ok",
    [
        ("points", None, True),
        ("points", {}, True),
        (None, {}, True),
        ("title", {"subtitle": "Students · 8 min"}, True),
        ("title", {"subtitle": "x" * 81}, False),
        ("title", {"quote": "wrong field"}, False),
        ("points", {"subtitle": "points has no fields"}, False),
        ("statement", {"quote": "Sleep is a skill.", "label": None}, True),
        ("statement", {"quote": 42}, False),
        ("closing", {"cta": "Try one change tonight", "sign_off": "Thank you · Questions?"}, True),
        ("closing", {"cta": "x" * 61}, False),
        ("two_column", {"left": {"heading": "Before", "items": ["a", "b"]}, "right": {"heading": "", "items": []}}, True),
        ("two_column", {"left": {"heading": "x" * 31, "items": []}}, False),
        ("two_column", {"left": {"heading": "A", "items": ["1", "2", "3", "4"]}}, False),
        ("two_column", {"left": {"heading": "A", "items": ["x" * 71]}}, False),
        ("two_column", {"left": {"heading": "A", "colour": "red"}}, False),
        ("two_column", {"left": "not an object"}, False),
        ("title", [], False),
    ],
)
def test_layout_data_check(db, layout, data, ok):
    value = None if data is None else json.dumps(data)
    assert db.one("select public.slide_layout_data_ok(%s, %s::jsonb)", (layout, value)) is ok


def test_slides_reject_bad_layout_data_and_talking_points(db):
    user = db.new_user()
    deck = db.new_presentation(user)
    with pytest.raises(CheckViolation):
        db.new_slide(user, deck, 1, layout="statement", layout_data=json.dumps({"quote": "x" * 121}))
    with pytest.raises(CheckViolation):
        db.new_slide(user, deck, 1, layout="hero")
    with pytest.raises(CheckViolation):
        db.new_slide(user, deck, 1, talking_points=["one", "two"])
    with pytest.raises(CheckViolation):
        db.new_slide(user, deck, 1, talking_points=["x" * 61, "b", "c"])
    with pytest.raises(CheckViolation):
        db.new_slide(user, deck, 1, bullets=["a", "b", "c", "d", "e", "f"])
    db.new_slide(user, deck, 1, talking_points=["a", "b", "c"], bullets=["x" * 160])


def test_a_slide_always_belongs_to_its_decks_owner(db):
    owner, other = db.new_user(), db.new_user()
    deck = db.new_presentation(owner)
    with pytest.raises(ForeignKeyViolation):
        db.new_slide(other, deck, 1)


def test_ai_decks_need_a_complete_brief(db):
    user = db.new_user()
    with pytest.raises(CheckViolation):
        db.new_presentation(user, goal=None)
    db.new_presentation(user, source="import", topic=None, audience=None, duration_min=None, goal=None, tone=None)


def test_import_paths_stay_in_the_users_folder(db):
    user, other = db.new_user(), db.new_user()
    insert = "insert into public.presentation_imports (user_id, storage_path, original_name) values (%s, %s, 'a.pptx')"
    db.conn.execute(insert, (user, f"{user}/deck.pptx"))
    for path in (f"{other}/deck.pptx", f"{user}/../{other}/deck.pptx", "deck.pptx"):
        with pytest.raises(CheckViolation):
            db.conn.execute(insert, (user, path))


def test_deleting_a_deck_unlinks_sessions(db):
    user = db.new_user()
    deck = db.new_presentation(user)
    session = db.one("insert into public.sessions (user_id, session_type, presentation_id) "
                     "values (%s, 'recording', %s) returning id", (user, deck))
    db.conn.execute("delete from public.presentations where id = %s", (deck,))
    assert db.one("select presentation_id from public.sessions where id = %s", (session,)) is None


# -- RLS and grants ---------------------------------------------------------------------


@pytest.fixture
def two_users(db):
    a, b = db.new_user(), db.new_user()
    deck_a, deck_b = db.new_presentation(a), db.new_presentation(b)
    return {
        "a": a, "b": b, "deck_a": deck_a, "deck_b": deck_b,
        "slide_a": db.new_slide(a, deck_a, 1), "slide_b": db.new_slide(b, deck_b, 1),
    }


def test_users_see_only_their_own_decks_and_slides(db, two_users):
    t = two_users
    with db.as_user(t["a"]):
        assert [str(r[0]) for r in db.all("select id from public.presentations")] == [t["deck_a"]]
        assert [str(r[0]) for r in db.all("select id from public.presentation_slides")] == [t["slide_a"]]


def test_owner_can_rename_and_retheme_but_not_touch_job_state(db, two_users):
    t = two_users
    with db.as_user(t["a"]):
        db.conn.execute("update public.presentations set title = 'New name', theme = 'ocean' where id = %s",
                        (t["deck_a"],))
    assert db.one("select title, theme from public.presentations where id = %s", (t["deck_a"],)) == ("New name", "ocean")
    for column, value in [("status", "ready"), ("job_progress", 100), ("slide_count", 9), ("est_seconds", 1),
                          ("render_status", "done"), ("original_path", "x"), ("user_id", t["b"])]:
        with pytest.raises(InsufficientPrivilege):
            with db.as_user(t["a"]):
                db.conn.execute(f"update public.presentations set {column} = %s where id = %s", (value, t["deck_a"]))


def test_browser_cannot_create_presentations(db, two_users):
    with pytest.raises(InsufficientPrivilege):
        with db.as_user(two_users["a"]):
            db.conn.execute("insert into public.presentations (user_id, title, source) values (%s, 'x', 'import')",
                            (two_users["a"],))


def test_other_users_rows_cannot_be_changed(db, two_users):
    t = two_users
    with db.as_user(t["a"]):
        assert db.conn.execute("update public.presentations set title = 'x' where id = %s", (t["deck_b"],)).rowcount == 0
        assert db.conn.execute("update public.presentation_slides set script = 'x' where id = %s",
                               (t["slide_b"],)).rowcount == 0
        assert db.conn.execute("delete from public.presentations where id = %s", (t["deck_b"],)).rowcount == 0


@pytest.mark.parametrize("owner_field", ["deck_b", "user_b"])
def test_slides_cannot_be_added_to_someone_elses_deck(db, two_users, owner_field):
    t = two_users
    deck, user = (t["deck_b"], t["a"]) if owner_field == "deck_b" else (t["deck_a"], t["b"])
    with pytest.raises(InsufficientPrivilege):
        with db.as_user(t["a"]):
            db.conn.execute("insert into public.presentation_slides (presentation_id, user_id, position) "
                            "values (%s, %s, 2)", (deck, user))


def test_owner_edits_slide_content_but_not_server_columns(db, two_users):
    t = two_users
    with db.as_user(t["a"]):
        db.conn.execute(
            "update public.presentation_slides set title = 'T', bullets = '{a}', script = 'one two', "
            "talking_points = '{a,b,c}', points_stale = true, layout = 'points', layout_data = '{}' where id = %s",
            (t["slide_a"],))
        db.conn.execute("insert into public.presentation_slides (presentation_id, user_id, position) values (%s, %s, 2)",
                        (t["deck_a"], t["a"]))
        db.conn.execute("delete from public.presentation_slides where position = 2")
    for column, value in [("image_path", f"{t['a']}/x.png"), ("word_count", 5), ("speaker_notes", "x"),
                          ("presentation_id", t["deck_b"]), ("user_id", t["b"])]:
        with pytest.raises(InsufficientPrivilege):
            with db.as_user(t["a"]):
                db.conn.execute(f"update public.presentation_slides set {column} = %s where id = %s",
                                (value, t["slide_a"]))


def test_owner_deletes_a_deck_and_its_slides_go_too(db, two_users):
    t = two_users
    with db.as_user(t["a"]):
        db.conn.execute("delete from public.presentations where id = %s", (t["deck_a"],))
    assert db.one("select count(*) from public.presentation_slides where id = %s", (t["slide_a"],)) == 0


def test_revisions_chat_imports_and_focus_areas_are_read_only_and_private(db, two_users):
    t = two_users
    for user, slide in ((t["a"], t["slide_a"]), (t["b"], t["slide_b"])):
        db.conn.execute("insert into public.slide_revisions (slide_id, user_id, snapshot, reason) "
                        "values (%s, %s, '{}', 'generation')", (slide, user))
        db.conn.execute("insert into public.refine_messages (slide_id, user_id, role, content) "
                        "values (%s, %s, 'user', 'Shorter please')", (slide, user))
        db.conn.execute("insert into public.presentation_imports (user_id, storage_path, original_name) "
                        "values (%s, %s, 'a.pptx')", (user, f"{user}/a.pptx"))
        db.conn.execute("insert into public.user_focus_areas (user_id, area, rank, source) "
                        "values (%s, 'pausing', 1, 'profile')", (user,))
    tables = ["slide_revisions", "refine_messages", "presentation_imports", "user_focus_areas"]
    with db.as_user(t["a"]):
        for table in tables:
            owners = {str(r[0]) for r in db.all(f"select user_id from public.{table}")}
            assert owners == {t["a"]}, table
        # Clear chat
        assert db.conn.execute("delete from public.refine_messages").rowcount == 1
    assert db.one("select count(*) from public.refine_messages") == 1  # B's chat is untouched

    writes = [
        "insert into public.slide_revisions (slide_id, user_id, snapshot, reason) values (%(s)s, %(u)s, '{}', 'restore')",
        "update public.refine_messages set content = 'x'",
        "insert into public.refine_messages (slide_id, user_id, role, content) values (%(s)s, %(u)s, 'user', 'x')",
        "update public.presentation_imports set status = 'committed'",
        "insert into public.user_focus_areas (user_id, area, rank, source) values (%(u)s, 'posture', 2, 'profile')",
        "delete from public.slide_revisions",
    ]
    for sql in writes:
        with pytest.raises(InsufficientPrivilege):
            with db.as_user(t["a"]):
                db.conn.execute(sql, {"s": t["slide_a"], "u": t["a"]})


def test_exercises_can_be_ticked_by_their_owner_only(db, two_users):
    t = two_users
    for user in (t["a"], t["b"]):
        db.conn.execute("insert into public.user_exercises (user_id, exercise_id, focus_area) "
                        "values (%s, 'pace-ladder', 'steady_pace')", (user,))
    with db.as_user(t["a"]):
        assert db.conn.execute("update public.user_exercises set completed_at = now()").rowcount == 1
        assert db.conn.execute("update public.user_exercises set completed_at = null").rowcount == 1
    for sql in ("update public.user_exercises set focus_area = 'posture'",
                "insert into public.user_exercises (user_id, exercise_id, focus_area) "
                "values (%(u)s, 'mark-your-pauses', 'steady_pace')",
                "delete from public.user_exercises"):
        with pytest.raises(InsufficientPrivilege):
            with db.as_user(t["a"]):
                db.conn.execute(sql, {"u": t["a"]})


def test_inactive_exercises_are_hidden(db, two_users):
    with db.conn.transaction(force_rollback=True):
        db.conn.execute("update public.exercise_catalog set active = false where id = 'pace-ladder'")
        db.conn.execute("select set_config('request.jwt.claim.sub', %s, true)", (two_users["a"],))
        db.conn.execute("set local role authenticated")
        assert db.one("select count(*) from public.exercise_catalog") == 59
    with pytest.raises(InsufficientPrivilege):
        with db.as_user(two_users["a"]):
            db.conn.execute("update public.exercise_catalog set title = 'x'")


@pytest.mark.parametrize("table", ["presentations", "presentation_slides", "exercise_catalog", "user_exercises"])
def test_signed_out_visitors_get_nothing(db, table):
    with pytest.raises(InsufficientPrivilege):
        with db.as_role("anon"):
            db.conn.execute(f"select * from public.{table}")


# -- Storage ------------------------------------------------------------------------------


def test_uploads_go_only_into_the_users_own_folder(db, two_users):
    t = two_users
    insert = "insert into storage.objects (bucket_id, name) values (%s, %s)"
    with db.as_user(t["a"]):
        db.conn.execute(insert, ("presentation-uploads", f"{t['a']}/deck.pptx"))
    for bucket, name in [("presentation-uploads", f"{t['b']}/deck.pptx"), ("presentation-uploads", "deck.pptx"),
                         ("slide-images", f"{t['a']}/{t['deck_a']}/1.png")]:
        with pytest.raises(InsufficientPrivilege):
            with db.as_user(t["a"]):
                db.conn.execute(insert, (bucket, name))


def test_slide_images_are_readable_by_their_owner_only(db, two_users):
    t = two_users
    for user, deck in ((t["a"], t["deck_a"]), (t["b"], t["deck_b"])):
        db.conn.execute("insert into storage.objects (bucket_id, name) values ('slide-images', %s)",
                        (f"{user}/{deck}/1.png",))
    with db.as_user(t["a"]):
        names = [r[0] for r in db.all("select name from storage.objects where bucket_id = 'slide-images'")]
        assert names == [f"{t['a']}/{t['deck_a']}/1.png"]
        # Uploads are never readable from the browser.
        assert db.all("select name from storage.objects where bucket_id = 'presentation-uploads'") == []
