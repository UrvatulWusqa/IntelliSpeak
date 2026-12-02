"""Tests for POST /api/auth/login and its lockout rules (FR1.7)."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.api import auth_routes
from app.core import config
from app.services.supabase_gateway import FailureResult, PasswordGrantResult, SupabaseUnavailable

GOOD_PASSWORD = "Correct-horse-1"
SESSION = {"access_token": "at", "refresh_token": "rt", "expires_in": 3600, "expires_at": 1, "token_type": "bearer"}


class FakeGateway:
    """In-memory stand-in that mirrors the SQL lockout functions."""

    def __init__(self, max_attempts=5, lock_minutes=15):
        self.max = max_attempts
        self.lock_minutes = lock_minutes
        self.attempts: dict[str, dict] = {}
        self.users = {"student@example.com": "user-1"}
        self.unconfirmed: set[str] = set()
        self.notifications: list[dict] = []
        self.grant_calls = 0
        self.grant_error: str | None = None
        self.down = False

    def _check(self):
        if self.down:
            raise SupabaseUnavailable("down")

    async def password_grant(self, email, password, captcha_token):
        self._check()
        self.grant_calls += 1
        if self.grant_error:
            return PasswordGrantResult(ok=False, status=400, error=self.grant_error)
        if email in self.users and password == GOOD_PASSWORD:
            if email in self.unconfirmed:
                return PasswordGrantResult(ok=False, status=400, error="email_not_confirmed")
            return PasswordGrantResult(ok=True, status=200, session=SESSION)
        return PasswordGrantResult(ok=False, status=400, error="invalid_credentials")

    async def lock_status(self, email):
        self._check()
        row = self.attempts.get(email)
        now = datetime.now(timezone.utc)
        return row["locked_until"] if row and row["locked_until"] and row["locked_until"] > now else None

    async def record_failure(self, email, ip):
        now = datetime.now(timezone.utc)
        row = self.attempts.setdefault(email, {"count": 0, "locked_until": None, "ip": None})
        if row["locked_until"] and row["locked_until"] <= now:
            row.update(count=0, locked_until=None)
        row["count"] += 1
        row["ip"] = ip
        if row["count"] >= self.max:
            row.update(count=0, locked_until=now + timedelta(minutes=self.lock_minutes))
            return FailureResult(0, row["locked_until"], True)
        return FailureResult(row["count"], row["locked_until"], False)

    async def reset_failures(self, email):
        self.attempts.pop(email, None)

    async def find_user_id(self, email):
        return self.users.get(email)

    async def notify(self, user_id, *, kind, title, body, link=None):
        self.notifications.append({"user_id": user_id, "kind": kind, "title": title, "link": link})


@pytest.fixture
def gateway():
    return FakeGateway()


@pytest.fixture
def client(monkeypatch, gateway):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    config.get_settings.cache_clear()
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[auth_routes.get_gateway] = lambda: gateway
    yield TestClient(app)
    config.get_settings.cache_clear()


def login(client, email="student@example.com", password=GOOD_PASSWORD, **extra):
    return client.post("/api/auth/login", json={"email": email, "password": password, **extra})


def test_login_is_public_and_returns_session(client):
    res = login(client)
    assert res.status_code == 200
    assert res.json()["access_token"] == "at"
    assert res.json()["refresh_token"] == "rt"


def test_email_is_normalised(client, gateway):
    assert login(client, email="  Student@Example.COM ").status_code == 200


def test_wrong_password_is_generic(client):
    res = login(client, password="nope")
    assert res.status_code == 401
    assert res.json() == {"detail": "The email or password is incorrect.", "code": "invalid_credentials"}


def test_unknown_email_gets_the_same_response(client):
    known = login(client, password="nope").json()
    unknown = login(client, email="nobody@example.com", password="nope").json()
    assert known == unknown


def test_fifth_failure_locks_and_notifies(client, gateway):
    for _ in range(4):
        assert login(client, password="nope").status_code == 401
    res = login(client, password="nope")
    assert res.status_code == 429
    assert res.json()["code"] == "account_locked"
    assert int(res.headers["retry-after"]) > 0
    assert gateway.notifications == [
        {"user_id": "user-1", "kind": "security", "title": "Sign-in paused after failed attempts", "link": "/profile"}
    ]


def test_locked_account_rejects_even_the_right_password_without_calling_supabase(client, gateway):
    for _ in range(5):
        login(client, password="nope")
    calls = gateway.grant_calls
    res = login(client)
    assert res.status_code == 429
    assert res.json()["code"] == "account_locked"
    assert gateway.grant_calls == calls


def test_unknown_email_locks_too_but_creates_no_notification(client, gateway):
    for _ in range(5):
        res = login(client, email="nobody@example.com", password="nope")
    assert res.json()["code"] == "account_locked"
    assert gateway.notifications == []


def test_success_resets_the_counter(client, gateway):
    for _ in range(4):
        login(client, password="nope")
    assert login(client).status_code == 200
    for _ in range(4):
        assert login(client, password="nope").status_code == 401


def test_expired_lock_allows_sign_in(client, gateway):
    for _ in range(5):
        login(client, password="nope")
    gateway.attempts["student@example.com"]["locked_until"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert login(client).status_code == 200


def test_unconfirmed_email_is_not_counted_as_failure(client, gateway):
    gateway.unconfirmed.add("student@example.com")
    res = login(client)
    assert res.status_code == 403
    assert res.json()["code"] == "email_not_confirmed"
    assert "student@example.com" not in gateway.attempts


@pytest.mark.parametrize(
    ("error", "status"),
    [("captcha_failed", 400), ("rate_limited", 429), ("unknown", 503)],
)
def test_other_supabase_errors_are_not_counted(client, gateway, error, status):
    gateway.grant_error = error
    res = login(client, password="nope")
    assert res.status_code == status
    assert res.json()["code"] == ("auth_unavailable" if error == "unknown" else error)
    assert gateway.attempts == {}


def test_supabase_down_returns_503(client, gateway):
    gateway.down = True
    res = login(client)
    assert res.status_code == 503
    assert res.json()["code"] == "auth_unavailable"


@pytest.mark.parametrize(
    "body",
    [{"email": "not-an-email", "password": "x"}, {"email": "a@b.co"}, {"email": "a@b.co", "password": ""}],
)
def test_invalid_payload_is_rejected(client, gateway, body):
    assert client.post("/api/auth/login", json=body).status_code == 422
    assert gateway.grant_calls == 0
