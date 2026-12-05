"""GET /api/content/usage (FR2.8.4)."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.api import content_routes
from app.core import config
from app.core.auth import AuthenticatedUser, get_current_user
from app.services.supabase_gateway import SupabaseUnavailable


class Store:
    def __init__(self, counts=None, down=False):
        self.counts = counts or {}
        self.down = down
        self.asked = []

    async def ai_usage_counts(self, user_id, window_start):
        if self.down:
            raise SupabaseUnavailable("down")
        self.asked.append((user_id, window_start))
        return self.counts


@pytest.fixture
def make_client(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("USER_DAILY_GENERATIONS", "5")
    monkeypatch.setenv("USER_DAILY_REFINES", "15")
    config.get_settings.cache_clear()

    def build(store, signed_in=True):
        from app.main import create_app

        app = create_app()
        app.dependency_overrides[content_routes.get_content_store] = lambda: store
        headers = {}
        if signed_in:
            # Skip JWT verification: the middleware is tested in test_auth.py.
            user = AuthenticatedUser(id="user-1", email="student@example.com", role="authenticated", claims={})
            app.dependency_overrides[get_current_user] = lambda: user
            monkeypatch.setattr("app.core.auth.verify_supabase_token", lambda token, settings=None: user)
            headers = {"Authorization": "Bearer test-token"}
        return TestClient(app), headers

    yield build
    config.get_settings.cache_clear()


def test_needs_a_token(make_client):
    client, _ = make_client(Store(), signed_in=False)
    res = client.get("/api/content/usage")
    assert res.status_code == 401


def test_returns_usage_for_both_buckets(make_client):
    store = Store({"generation": 2, "refine": 7})
    client, headers = make_client(store)
    res = client.get("/api/content/usage", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["generation"]["used"] == 2 and body["generation"]["limit"] == 5
    assert body["refine"]["used"] == 7 and body["refine"]["limit"] == 15
    resets = datetime.fromisoformat(body["generation"]["resets_at"])
    assert resets.utcoffset() is not None and resets.utcoffset().total_seconds() == 0
    assert resets.hour in (7, 8) and resets.minute == 0  # midnight Pacific, in UTC
    assert body["refine"]["resets_at"] == body["generation"]["resets_at"]
    assert store.asked[0][0] == "user-1"


def test_unused_buckets_are_zero(make_client):
    client, headers = make_client(Store())
    body = client.get("/api/content/usage", headers=headers).json()
    assert body["generation"]["used"] == 0 and body["refine"]["used"] == 0


def test_database_down_is_503_in_module_1_error_shape(make_client):
    client, headers = make_client(Store(down=True))
    res = client.get("/api/content/usage", headers=headers)
    assert res.status_code == 503
    assert res.json()["code"] == "service_unavailable"
    assert isinstance(res.json()["detail"], str)
