"""save_focus_areas, assign_more_exercises and the coaching table rules (spec 6.9)."""

import psycopg
import pytest

pytestmark = pytest.mark.db


def save(db, user, areas, level="intermediate", source="profile", hash_="h1"):
    with db.as_role("service_role"):
        db.one("select public.save_focus_areas(%s, %s, %s, %s, %s)", (user, areas, source, hash_, level))


def more(db, user, area, level="intermediate", count=3):
    with db.as_role("service_role"):
        return db.one("select public.assign_more_exercises(%s, %s, %s, %s)", (user, area, level, count))


def refused(fn):
    with pytest.raises(psycopg.errors.RaiseException) as exc:
        fn()
    return exc.value.diag.message_primary


def assigned(db, user, area=None):
    sql = ("select e.exercise_id from public.user_exercises e join public.exercise_catalog c on c.id = e.exercise_id "
           "where e.user_id = %s" + (" and e.focus_area = %s" if area else "") + " order by e.focus_area, c.sort_order")
    return [r[0] for r in db.all(sql, (user, area) if area else (user,))]


def first_at_level(db, area, level, n=3):
    return [r[0] for r in db.all(
        "select id from public.exercise_catalog where focus_area = %s and active and %s = any(skill_levels) "
        "order by sort_order limit %s", (area, level, n))]


def tick(db, user, area):
    db.conn.execute("update public.user_exercises set completed_at = now() where user_id = %s and focus_area = %s",
                    (user, area))


def test_save_ranks_the_areas_and_assigns_three_each_at_the_users_level(db):
    user = db.new_user()
    save(db, user, ["filler_words", "posture", "steady_pace"], level="beginner", hash_="abc")
    assert db.all("select area, rank, source, input_hash from public.user_focus_areas where user_id = %s "
                  "order by rank", (user,)) == [
        ("filler_words", 1, "profile", "abc"), ("posture", 2, "profile", "abc"), ("steady_pace", 3, "profile", "abc")]
    for area in ("filler_words", "posture", "steady_pace"):
        assert assigned(db, user, area) == first_at_level(db, area, "beginner")
    levels = db.all("select c.skill_levels from public.user_exercises e join public.exercise_catalog c "
                    "on c.id = e.exercise_id where e.user_id = %s", (user,))
    assert len(levels) == 9 and all("beginner" in row[0] for row in levels)


def test_re_ranking_keeps_dropped_areas_exercises_and_does_not_reassign(db):
    user = db.new_user()
    save(db, user, ["steady_pace", "filler_words", "confident_openings"])
    tick(db, user, "confident_openings")
    save(db, user, ["gestures", "steady_pace"], hash_="h2")
    assert db.all("select area, rank from public.user_focus_areas where user_id = %s order by rank", (user,)) == \
        [("gestures", 1), ("steady_pace", 2)]
    # The dropped area's ticks are still there; steady_pace wasn't given 3 more.
    assert db.one("select count(*) from public.user_exercises where user_id = %s and focus_area = "
                  "'confident_openings' and completed_at is not null", (user,)) == 3
    assert len(assigned(db, user, "steady_pace")) == 3
    assert len(assigned(db, user, "gestures")) == 3
    save(db, user, ["confident_openings"], hash_="h3")
    assert len(assigned(db, user, "confident_openings")) == 3


def test_save_rejects_bad_input(db):
    user = db.new_user()
    assert refused(lambda: save(db, user, ["steady_pace", "pausing", "posture", "gestures"])) == "invalid_state"
    assert refused(lambda: save(db, user, ["steady_pace"], source="guess")) == "invalid_state"
    assert refused(lambda: save(db, user, ["steady_pace"], level="expert")) == "invalid_state"
    with pytest.raises(psycopg.errors.CheckViolation):
        save(db, user, ["not_an_area"])
    with pytest.raises(psycopg.errors.UniqueViolation):
        save(db, user, ["steady_pace", "steady_pace"])
    assert db.one("select count(*) from public.user_focus_areas where user_id = %s", (user,)) == 0


def test_an_empty_list_clears_the_ranking(db):
    user = db.new_user()
    save(db, user, ["steady_pace"])
    save(db, user, [], hash_="h2")
    assert db.one("select count(*) from public.user_focus_areas where user_id = %s", (user,)) == 0


def test_more_needs_every_assigned_exercise_done(db):
    user = db.new_user()
    save(db, user, ["pausing"])
    assert refused(lambda: more(db, user, "pausing")) == "invalid_state"
    db.conn.execute("update public.user_exercises set completed_at = now() where user_id = %s and exercise_id = %s",
                    (user, assigned(db, user, "pausing")[0]))
    assert refused(lambda: more(db, user, "pausing")) == "invalid_state"


def test_more_assigns_the_next_ones_in_order_then_runs_out(db):
    user = db.new_user()
    save(db, user, ["pausing"])
    tick(db, user, "pausing")
    every = first_at_level(db, "pausing", "intermediate", 6)
    added = more(db, user, "pausing")
    assert added == min(3, len(every) - 3)
    assert assigned(db, user, "pausing") == every[:3 + added]
    tick(db, user, "pausing")
    while len(assigned(db, user, "pausing")) < len(every):
        more(db, user, "pausing")
        tick(db, user, "pausing")
    assert refused(lambda: more(db, user, "pausing")) == "no_more_exercises"


def test_more_count_is_kept_between_one_and_six(db):
    user = db.new_user()
    save(db, user, ["steady_pace"], level="advanced")
    tick(db, user, "steady_pace")
    assert more(db, user, "steady_pace", level="advanced", count=0) == 1


def test_more_only_for_a_current_focus_area(db):
    user = db.new_user()
    save(db, user, ["steady_pace"])
    with pytest.raises(psycopg.errors.NoDataFound) as exc:
        more(db, user, "posture")
    assert exc.value.diag.message_primary == "not_found"


def test_the_browser_cannot_call_either_function(db):
    user = db.new_user()
    for sql, args in (("select public.save_focus_areas(%s, %s, 'profile', 'h', 'beginner')", (user, ["pausing"])),
                      ("select public.assign_more_exercises(%s, 'pausing', 'beginner', 3)", (user,))):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.as_user(user):
                db.one(sql, args)


def test_the_browser_can_tick_its_own_exercises_and_nothing_else(db):
    user, other = db.new_user(), db.new_user()
    save(db, user, ["pausing"])
    save(db, other, ["pausing"])
    first = assigned(db, user, "pausing")[0]
    with db.as_user(user):
        db.conn.execute("update public.user_exercises set completed_at = now() where exercise_id = %s", (first,))
        assert db.one("select count(*) from public.user_exercises") == 3      # only its own rows
        assert db.one("select count(*) from public.user_focus_areas") == 1
    assert db.one("select count(*) from public.user_exercises where completed_at is not null "
                  "and user_id in (%s, %s)", (user, other)) == 1
    for sql in ("update public.user_exercises set focus_area = 'posture' where exercise_id = %s",
                "update public.user_exercises set assigned_at = now() where exercise_id = %s",
                "delete from public.user_exercises where exercise_id = %s"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.as_user(user):
                db.conn.execute(sql, (first,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_user(user):
            db.conn.execute("insert into public.user_exercises (user_id, exercise_id, focus_area) "
                            "values (%s, 'pace-ladder', 'steady_pace')", (user,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_user(user):
            db.conn.execute("update public.user_focus_areas set rank = 2")
