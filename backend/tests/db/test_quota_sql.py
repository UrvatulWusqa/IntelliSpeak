"""reserve_ai_quota, refund_ai_quota and get_ai_usage in SQL (spec 4.4, 6.10)."""

import threading

import psycopg
import pytest

pytestmark = pytest.mark.db

RESERVE = "select public.reserve_ai_quota(%s, %s, %s, %s, %s, %s)"


@pytest.fixture(autouse=True)
def empty_usage(db):
    # The project limit sums every user's rows, so each test starts from zero.
    db.conn.execute("delete from public.ai_usage")  # presentations.job_usage_id is set null


@pytest.fixture
def window(db):
    return db.one("select now() - interval '1 hour'")


def reserve(db, user, window, *, kind="outline", bucket="generation", user_limit=5, project_limit=200):
    with db.as_role("service_role"):
        return db.one(RESERVE, (user, kind, bucket, user_limit, project_limit, window))


def refused(exc_info):
    return exc_info.value.diag.message_primary


def test_reserve_adds_a_counted_reserved_row(db, window):
    user = db.new_user()
    usage_id = reserve(db, user, window, kind="points", bucket="refine")
    row = db.one("select user_id::text, kind, bucket, counted, status, gemini_requests from public.ai_usage where id = %s",
                 (usage_id,))
    assert row == (user, "points", "refine", True, "reserved", 1)


def test_user_limit(db, window):
    user = db.new_user()
    reserve(db, user, window, user_limit=2)
    reserve(db, user, window, user_limit=2)
    with pytest.raises(psycopg.errors.RaiseException) as exc:
        reserve(db, user, window, user_limit=2)
    assert refused(exc) == "user_quota"
    assert db.one("select count(*) from public.ai_usage") == 2  # nothing added


def test_refund_gives_the_slot_back(db, window):
    user = db.new_user()
    first = reserve(db, user, window, user_limit=2)
    reserve(db, user, window, user_limit=2)
    with db.as_role("service_role"):
        db.conn.execute("select public.refund_ai_quota(%s, 'error')", (first,))
    assert db.one("select counted, status from public.ai_usage where id = %s", (first,)) == (False, "error")
    reserve(db, user, window, user_limit=2)


def test_buckets_and_users_are_separate(db, window):
    a, b = db.new_user(), db.new_user()
    reserve(db, a, window, user_limit=1)
    with pytest.raises(psycopg.errors.RaiseException):
        reserve(db, a, window, user_limit=1)
    reserve(db, a, window, kind="refine", bucket="refine", user_limit=1)
    reserve(db, b, window, user_limit=1)


def test_rows_before_the_window_do_not_count(db, window):
    user = db.new_user()
    reserve(db, user, window, user_limit=1)
    db.conn.execute("update public.ai_usage set created_at = %s - interval '1 minute'", (window,))
    reserve(db, user, window, user_limit=1, project_limit=1)


def test_project_limit_counts_every_user_and_every_request(db, window):
    a, b, c = db.new_user(), db.new_user(), db.new_user()
    first = reserve(db, a, window, project_limit=5)
    # That call needed 3 Gemini requests (retries) and was refunded: still 3 for the project.
    db.conn.execute("update public.ai_usage set gemini_requests = 3, counted = false, status = 'error' where id = %s",
                    (first,))
    reserve(db, b, window, project_limit=5)  # 4
    reserve(db, b, window, project_limit=5)  # 5
    with pytest.raises(psycopg.errors.RaiseException) as exc:
        reserve(db, c, window, project_limit=5)
    assert refused(exc) == "project_quota"


def test_user_limit_is_reported_before_project_limit(db, window):
    user = db.new_user()
    reserve(db, user, window, user_limit=1, project_limit=1)
    with pytest.raises(psycopg.errors.RaiseException) as exc:
        reserve(db, user, window, user_limit=1, project_limit=1)
    assert refused(exc) == "user_quota"


def test_kind_must_match_its_bucket(db, window):
    with pytest.raises(psycopg.errors.CheckViolation):
        reserve(db, db.new_user(), window, kind="outline", bucket="refine")


def test_get_ai_usage_counts_only_counted_rows_in_the_window(db, window):
    user = db.new_user()
    reserve(db, user, window)
    refunded = reserve(db, user, window)
    reserve(db, user, window, kind="refine", bucket="refine")
    old = reserve(db, user, window, kind="points", bucket="refine")
    db.conn.execute("update public.ai_usage set counted = false where id = %s", (refunded,))
    db.conn.execute("update public.ai_usage set created_at = %s - interval '1 day' where id = %s", (window, old))
    reserve(db, db.new_user(), window)  # someone else's
    with db.as_role("service_role"):
        rows = dict(db.all("select bucket, used from public.get_ai_usage(%s, %s)", (user, window)))
    assert rows == {"generation": 1, "refine": 1}


@pytest.mark.parametrize("same_user", [True, False], ids=["users-last-slot", "projects-last-slot"])
def test_parallel_requests_cannot_both_take_the_last_slot(pg_dsn, db, window, same_user):
    first, second = db.new_user(), db.new_user()
    owner_of_second = first if same_user else second
    reserve(db, first, window)  # 1 used: one slot left for the user (limit 2) or the project (limit 2)
    limits = (2, 200) if same_user else (200, 2)

    with psycopg.connect(pg_dsn) as a, psycopg.connect(pg_dsn) as b:
        a.execute("set role service_role")
        b.execute("set role service_role")
        # A takes the last slot and holds its transaction (and the lock) open.
        a.execute(RESERVE, (first, "outline", "generation", *limits, window))
        outcome = {}

        def run_b():
            try:
                outcome["id"] = b.execute(RESERVE, (owner_of_second, "outline", "generation", *limits, window)).fetchone()
                b.commit()
            except psycopg.Error as exc:
                outcome["error"] = exc
                b.rollback()

        thread = threading.Thread(target=run_b)
        thread.start()
        thread.join(0.5)
        assert thread.is_alive(), "B should wait for A's lock"
        a.commit()
        thread.join(10)
        assert not thread.is_alive()

    assert "id" not in outcome
    assert outcome["error"].diag.message_primary == ("user_quota" if same_user else "project_quota")
    assert db.one("select count(*) from public.ai_usage") == 2


@pytest.mark.parametrize("role", ["authenticated", "anon"])
@pytest.mark.parametrize(
    "sql",
    [
        "select public.reserve_ai_quota(%(u)s, 'outline', 'generation', 999, 999, now())",
        "select public.refund_ai_quota(1, 'error')",
        "select * from public.get_ai_usage(%(u)s, now())",
        "select * from public.ai_usage",
        "update public.ai_usage set counted = false",
        "insert into public.ai_usage (user_id, kind, bucket) values (%(u)s, 'outline', 'generation')",
    ],
    ids=["reserve", "refund", "get-usage", "read", "update", "insert"],
)
def test_the_browser_cannot_touch_quotas(db, role, sql):
    user = db.new_user()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_role(role, user):
            db.conn.execute(sql, {"u": user})
