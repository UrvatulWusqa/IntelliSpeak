"""create_ai_presentation and replace_outline (spec 6.2)."""

import json

import psycopg
import pytest

pytestmark = pytest.mark.db

BRIEF = {
    "topic": "Sleep and attention", "audience": "Classmates", "notes": "", "duration_min": 8,
    "goal": "inform", "tone": "conversational", "theme": "ocean",
}


def outline(n, prefix="Slide"):
    return [{"title": f"{prefix} {i}", "points": f"Point {i}"} for i in range(1, n + 1)]


def create(db, user, slides, brief=BRIEF):
    with db.as_role("service_role"):
        return str(db.one("select public.create_ai_presentation(%s, %s::jsonb, %s::jsonb)",
                          (user, json.dumps(brief), json.dumps(slides))))


def replace(db, deck, user, slides):
    with db.as_role("service_role"):
        db.conn.execute("select public.replace_outline(%s, %s, %s::jsonb)", (deck, user, json.dumps(slides)))


def slides_of(db, deck):
    return db.all("select position, title, bullets from public.presentation_slides "
                  "where presentation_id = %s order by position", (deck,))


def test_create_saves_the_deck_and_its_outline(db):
    user = db.new_user()
    deck = create(db, user, outline(3) + [{"title": "Close", "points": ""}])
    row = db.one("select title, topic, audience, notes, duration_min, goal, tone, theme, source, status, slide_count "
                 "from public.presentations where id = %s", (deck,))
    assert row == ("Sleep and attention", "Sleep and attention", "Classmates", None, 8, "inform",
                   "conversational", "ocean", "ai", "outline", 4)
    assert slides_of(db, deck) == [
        (1, "Slide 1", ["Point 1"]), (2, "Slide 2", ["Point 2"]), (3, "Slide 3", ["Point 3"]), (4, "Close", []),
    ]


def test_create_is_all_or_nothing(db):
    user = db.new_user()
    before = db.one("select count(*) from public.presentations where user_id = %s", (user,))
    with pytest.raises(psycopg.errors.CheckViolation):
        create(db, user, outline(2) + [{"title": "x" * 151, "points": ""}])  # title too long
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        create(db, user, outline(2))  # too few slides
    assert db.one("select count(*) from public.presentations where user_id = %s", (user,)) == before


def test_replace_swaps_every_slide_and_resets_a_failed_deck(db):
    user = db.new_user()
    deck = create(db, user, outline(5))
    db.conn.execute("update public.presentations set status = 'failed', job_error = 'ai_unavailable', "
                    "job_progress = 40 where id = %s", (deck,))
    replace(db, deck, user, outline(4, "New"))
    assert [r[1] for r in slides_of(db, deck)] == ["New 1", "New 2", "New 3", "New 4"]
    assert db.one("select status, job_error, job_progress, slide_count from public.presentations where id = %s",
                  (deck,)) == ("outline", None, 0, 4)


@pytest.mark.parametrize("status", ["generating", "ready", "needs_script"])
def test_replace_refuses_other_statuses_and_keeps_the_slides(db, status):
    user = db.new_user()
    deck = create(db, user, outline(3))
    db.conn.execute("update public.presentations set status = %s where id = %s", (status, deck))
    with pytest.raises(psycopg.errors.RaiseException) as exc:
        replace(db, deck, user, outline(4, "New"))
    assert exc.value.diag.message_primary == "invalid_state"
    assert [r[1] for r in slides_of(db, deck)] == ["Slide 1", "Slide 2", "Slide 3"]


def test_replace_refuses_someone_elses_deck(db):
    owner, other = db.new_user(), db.new_user()
    deck = create(db, owner, outline(3))
    with pytest.raises(psycopg.errors.RaiseException):
        replace(db, deck, other, outline(3, "Stolen"))
    assert slides_of(db, deck)[0][1] == "Slide 1"


def test_a_bad_new_outline_keeps_the_old_one(db):
    user = db.new_user()
    deck = create(db, user, outline(3))
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        replace(db, deck, user, outline(26))
    assert len(slides_of(db, deck)) == 3


@pytest.mark.parametrize("role", ["authenticated", "anon"])
@pytest.mark.parametrize("sql", [
    "select public.create_ai_presentation(%(u)s, '{}'::jsonb, '[]'::jsonb)",
    "select public.replace_outline(gen_random_uuid(), %(u)s, '[]'::jsonb)",
    "select public.insert_outline_slides(gen_random_uuid(), %(u)s, '[]'::jsonb)",
], ids=["create", "replace", "insert-helper"])
def test_the_browser_cannot_call_them(db, role, sql):
    user = db.new_user()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_role(role, user):
            db.conn.execute(sql, {"u": user})


def test_not_even_the_service_role_can_call_the_helper(db):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_role("service_role"):
            db.conn.execute("select public.insert_outline_slides(gen_random_uuid(), gen_random_uuid(), '[]'::jsonb)")
