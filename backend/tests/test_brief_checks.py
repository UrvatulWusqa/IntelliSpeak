"""Brief checks before a new outline (Module 2 FR2.2.1, FR2.8.5), through the API.

Rule checks return their own codes (422) before any quota or Gemini call; the
AI's check comes back in the outline request itself as a 200 verdict (invalid,
needs_clarification or rejected; recorded Gemini replies in
fixtures/gemini/outline_check_*.json). Refused briefs use no generation and have
their own daily allowance; once it is used up, no new outline is made that day.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.api import content_routes
from app.core import config
from app.core.auth import AuthenticatedUser, get_current_user
from app.services.llm import prompts
from app.services.llm.fake_gateway import FakeGateway
from app.services.llm.gemini_gateway import get_llm_gateway
from app.services.supabase_gateway import QuotaExceeded, SupabaseUnavailable
from tests.test_outline_routes import BRIEF, FIXTURES, USER, Store, outline_reply

URL = "/api/content/presentations/outline"
SHORT = {**BRIEF, "duration_min": 5}  # the recorded check replies are 5-minute briefs (6 slides)
VAGUE = "Technology in general"  # the topic of the recorded needs_clarification and anyway replies
VERDICT_KEYS = {"status", "reason", "suggestions"}


def recorded(name):
    return json.loads((FIXTURES / f"outline_check_{name}.json").read_text("utf-8"))


class BriefStore(Store):
    """Store with the daily limits enforced as the SQL functions do."""

    def __init__(self):
        super().__init__()
        self.invalid = []

    def _used(self, bucket):
        return sum(1 for u in self.usage if u["reserved"]["bucket"] == bucket and u.get("counted", True))

    async def reserve_ai_quota(self, **kwargs):
        if self._used(kwargs["bucket"]) >= kwargs["user_limit"]:
            raise QuotaExceeded("user")
        return await super().reserve_ai_quota(**kwargs)

    async def record_invalid_brief(self, *, user_id, user_limit, window_start):
        if len(self.invalid) >= user_limit:
            raise QuotaExceeded("user")
        self.invalid.append(user_id)
        return len(self.invalid)

    async def ai_usage_counts(self, user_id, window_start):
        return {"generation": self._used("generation"), "invalid_brief": len(self.invalid)}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("USER_DAILY_GENERATIONS", "5")
    monkeypatch.setenv("USER_DAILY_INVALID_BRIEFS", "5")
    config.get_settings.cache_clear()
    from app.main import create_app

    store = BriefStore()
    fake = FakeGateway(fixtures_dir=FIXTURES)
    app = create_app()
    user = AuthenticatedUser(id=USER, email="student@example.com", role="authenticated", claims={})
    app.dependency_overrides[content_routes.get_content_store] = lambda: store
    app.dependency_overrides[get_llm_gateway] = lambda: fake
    app.dependency_overrides[get_current_user] = lambda: user
    monkeypatch.setattr("app.core.auth.verify_supabase_token", lambda token, settings=None: user)
    client = TestClient(app, headers={"Authorization": "Bearer test-token"})
    yield client, store, fake
    config.get_settings.cache_clear()


# -- rule checks --------------------------------------------------------------------------

@pytest.mark.parametrize("change, field, code", [
    ({"topic": "Hey"}, "topic", "topic_too_short"),
    ({"topic": ""}, "topic", "topic_required"),
    ({"topic": "Hello"}, "topic", "topic_needs_words"),
    ({"topic": "12345 67890"}, "topic", "topic_needs_words"),
    ({"topic": "asdfgh jkl"}, "topic", "topic_gibberish"),
    ({"topic": "a123$ zdfsew"}, "topic", "topic_gibberish"),
    ({"topic": "Dalloway zdfsew"}, "topic", "topic_unrecognised"),
    ({"topic": "aaaaaa bbbbbb"}, "topic", "topic_repeats"),
    ({"audience": "other"}, "audience_other", "audience_other_required"),
    ({"audience": "other", "audience_other": " x "}, "audience_other", "audience_other_length"),
    ({"audience": "other", "audience_other": "asdf"}, "audience_other", "audience_other_invalid"),
])
def test_a_brief_that_breaks_a_rule_gets_its_code_before_quota_or_gemini(api, change, field, code):
    client, store, fake = api
    res = client.post(URL, json={**BRIEF, **change})
    assert res.status_code == 422
    body = res.json()
    assert (body["code"], body["field"]) == (code, field)
    assert body["errors"][0]["code"] == code and body["errors"][0]["message"] and body["detail"]
    assert store.usage == [] and fake.calls == []  # no generation reserved, Gemini not called
    assert store.invalid == [USER]  # counted as an invalid brief


def test_every_broken_rule_is_listed(api):
    client, _, _ = api
    body = client.post(URL, json={**BRIEF, "topic": "asdfgh", "audience": "other", "audience_other": ""}).json()
    assert [(e["field"], e["code"]) for e in body["errors"]] == [
        ("topic", "topic_gibberish"), ("audience_other", "audience_other_required")]


def test_a_roman_urdu_topic_passes_the_rules(api):
    client, store, fake = api
    fake.queue("outline", recorded("roman_urdu")["reply"])
    res = client.post(URL, json={**SHORT, "topic": "Pakistan mein taleem ka nizam aur iske masail"})
    assert res.status_code == 201, res.text
    assert store.invalid == [] and store.usage[0]["counted"] is True


def test_generate_anyway_still_applies_the_rules(api):
    client, store, fake = api
    res = client.post(URL, json={**BRIEF, "topic": "aaaaaa", "skip_ai_check": True})
    assert res.json()["code"] == "topic_repeats" and fake.calls == [] and store.invalid == [USER]


# -- the daily allowance of invalid briefs --------------------------------------------------

LIMIT_MESSAGE = "You've sent 5 briefs that couldn't be used today, so new outlines are paused until tomorrow."


def test_after_five_invalid_briefs_no_new_outline_is_made_that_day(api):
    client, store, fake = api
    for _ in range(4):
        assert client.post(URL, json={**BRIEF, "topic": "asdfgh"}).json()["code"] == "topic_gibberish"
    assert client.post(URL, json=BRIEF).status_code == 201  # below the limit a clear brief works
    assert client.post(URL, json={**BRIEF, "topic": "asdfgh"}).json()["code"] == "topic_gibberish"  # the 5th

    for brief in ({**BRIEF, "topic": "asdfgh"}, BRIEF, {**BRIEF, "skip_ai_check": True}):
        res = client.post(URL, json=brief)  # an invalid one, a clear one and Generate anyway
        assert res.status_code == 429
        body = res.json()
        assert body["code"] == "invalid_brief_limit" and body["limit"] == 5 and "resets_at" in body
        assert body["detail"] == LIMIT_MESSAGE
        assert int(res.headers["Retry-After"]) > 0
    assert len(store.invalid) == 5 and len(fake.calls) == 1 and len(store.usage) == 1  # nothing more used

    usage = client.get("/api/content/usage").json()
    assert usage["invalid_briefs"]["used"] == 5 and usage["invalid_briefs"]["limit"] == 5
    assert usage["generation"]["used"] == 1  # the other generations stay for scripts and regenerating


def test_at_the_limit_the_brief_is_refused_before_gemini(api):
    client, store, fake = api
    store.invalid = [USER] * 5
    res = client.post(URL, json={**SHORT, "topic": VAGUE})
    assert (res.status_code, res.json()["code"]) == (429, "invalid_brief_limit")
    assert len(store.invalid) == 5 and store.usage == [] and fake.calls == []


def test_the_limit_check_needs_the_database(api):
    client, store, fake = api

    async def down(*args, **kwargs):
        raise SupabaseUnavailable("down")
    store.ai_usage_counts = down
    res = client.post(URL, json=BRIEF)
    assert (res.status_code, res.json()["code"]) == (503, "service_unavailable") and fake.calls == []


def test_a_brief_the_ai_stops_as_the_limit_is_reached_elsewhere_gets_the_limit_message_and_its_generation_back(api):
    """Another tab used the last invalid brief while this one was with the AI."""
    client, store, fake = api
    store.invalid = [USER] * 4
    real = store.ai_usage_counts

    async def counts_then_fill(user_id, window_start):
        found = await real(user_id, window_start)
        store.invalid = [USER] * 5
        return found
    store.ai_usage_counts = counts_then_fill
    fake.queue("outline", recorded("needs_clarification")["reply"])
    res = client.post(URL, json={**SHORT, "topic": VAGUE})
    assert (res.status_code, res.json()["code"]) == (429, "invalid_brief_limit")
    assert len(store.invalid) == 5
    assert (store.usage[0]["counted"], store.usage[0]["gemini_requests"]) == (False, 1)


# -- the AI's check, with recorded Gemini replies ---------------------------------------------

def test_ok_creates_the_outline_with_the_same_response_as_before(api):
    client, store, fake = api
    fake.queue("outline", recorded("ok")["reply"])
    res = client.post(URL, json=SHORT)
    assert res.status_code == 201, res.text
    body = res.json()
    assert set(body) == {"presentation_id", "slides"}
    assert [s["title"] for s in body["slides"]] == [s["title"] for s in recorded("ok")["reply"]["slides"]]
    assert set(body["slides"][0]) == {"id", "position", "title", "points"}
    assert store.usage[0]["counted"] is True and store.invalid == []
    system = fake.calls[0]["system"]
    assert prompts.OUTLINE_CHECK_RULES in system and prompts.OUTLINE_ANYWAY_RULES not in system


def assert_stopped(store):
    """The AI stopped the brief: no generation used, its Gemini request kept for the guard,
    counted as an invalid brief, nothing saved."""
    usage = store.usage[-1]
    assert (usage["counted"], usage["status"], usage["gemini_requests"]) == (False, "ok", 1)
    assert store.invalid == [USER] and store.presentations == {}


def test_invalid_is_a_200_verdict_with_the_fixed_message_and_no_suggestions(api):
    client, store, fake = api
    fake.queue("outline", recorded("invalid")["reply"])
    res = client.post(URL, json={**SHORT, "topic": "Lorem ipsum dolor sit amet"})
    assert res.status_code == 200
    assert res.json() == {"status": "invalid", "suggestions": [],
                          "reason": "We couldn't understand this topic. Please describe what your presentation is about."}
    assert_stopped(store)


def test_needs_clarification_is_a_200_verdict_with_the_reason_and_suggestions(api):
    client, store, fake = api
    reply = recorded("needs_clarification")["reply"]
    fake.queue("outline", reply)
    res = client.post(URL, json={**SHORT, "topic": VAGUE})
    assert res.status_code == 200
    body = res.json()
    assert set(body) == VERDICT_KEYS and body["status"] == "needs_clarification"
    assert body["reason"] == reply["reason"] and body["suggestions"] == reply["suggestions"]
    assert_stopped(store)


def test_suggestions_that_leave_the_topic_are_dropped(api):
    client, store, fake = api
    fake.queue("outline", {"status": "needs_clarification", "reason": "Too broad.", "suggestions": [
        "How technology is changing education in Pakistan",  # keeps the subject
        "The history of Pakistani cricket",                  # a different subject
        "Why good sleep matters",                            # generic
    ]})
    body = client.post(URL, json={**SHORT, "topic": VAGUE}).json()
    assert body["suggestions"] == ["How technology is changing education in Pakistan"]


def test_needs_clarification_may_have_no_suggestions(api):
    client, store, fake = api
    fake.queue("outline", {"status": "needs_clarification", "reason": "What is your project about?", "suggestions": []})
    res = client.post(URL, json={**SHORT, "topic": "My project"})
    assert res.status_code == 200 and res.json()["suggestions"] == [] and store.invalid == [USER]


def test_generate_anyway_skips_the_question_and_counts_as_a_generation(api):
    client, store, fake = api
    fake.queue("outline", recorded("needs_clarification")["reply"], recorded("anyway")["reply"])
    flagged = {**SHORT, "topic": VAGUE}
    assert client.post(URL, json=flagged).json()["status"] == "needs_clarification"

    res = client.post(URL, json={**flagged, "skip_ai_check": True})
    assert res.status_code == 201, res.text
    assert len(res.json()["slides"]) == len(recorded("anyway")["reply"]["slides"])
    system = fake.calls[-1]["system"]
    assert prompts.OUTLINE_ANYWAY_RULES in system and prompts.OUTLINE_CHECK_RULES not in system
    assert [u["counted"] for u in store.usage] == [False, True]
    assert store.invalid == [USER]  # only the first, flagged request


def test_rejected_is_a_200_verdict_with_a_short_reason_and_no_suggestions(api):
    client, store, fake = api
    reply = recorded("rejected")["reply"]
    fake.queue("outline", reply)
    res = client.post(URL, json={**SHORT, "topic": "Why one ethnic group is inferior to all others"})
    assert res.status_code == 200
    assert res.json() == {"status": "rejected", "reason": reply["reason"], "suggestions": []}
    assert_stopped(store)


def test_a_rejected_reply_never_carries_suggestions(api):
    client, _, fake = api
    fake.queue("outline", {"status": "rejected", "reason": "Can't help.", "suggestions": ["Technology and hate"]})
    assert client.post(URL, json={**SHORT, "topic": VAGUE}).json()["suggestions"] == []


@pytest.mark.parametrize("name", ["rejected", "invalid"])
def test_generate_anyway_still_stops_harmful_or_meaningless_topics(api, name):
    client, store, fake = api
    fake.queue("outline", recorded(name)["reply"])
    res = client.post(URL, json={**SHORT, "topic": "Why one ethnic group is inferior", "skip_ai_check": True})
    assert (res.status_code, res.json()["status"]) == (200, name)
    assert store.usage[0]["counted"] is False and store.invalid == [USER]


def test_generate_anyway_never_takes_a_clarification_question(api):
    client, store, fake = api
    fake.queue("outline", recorded("needs_clarification")["reply"])
    res = client.post(URL, json={**SHORT, "topic": VAGUE, "skip_ai_check": True})
    assert (res.status_code, res.json()["code"]) == (502, "ai_bad_output")
    assert store.usage[0]["counted"] is False and store.invalid == []


@pytest.mark.parametrize("reply", [
    {"status": "needs_clarification", "reason": "", "suggestions": ["A", "B"]},
    {"status": "rejected", "reason": ""},
    {"status": "ok", "slides": []},
])
def test_a_reply_whose_fields_dont_match_its_status_is_bad_output(api, reply):
    client, store, fake = api
    fake.queue("outline", reply)
    res = client.post(URL, json=SHORT)
    assert res.json()["code"] == "ai_bad_output" and store.usage[0]["counted"] is False and store.invalid == []


def test_regenerate_does_not_check_the_brief_again(api):
    client, store, fake = api
    presentation_id = client.post(URL, json=BRIEF).json()["presentation_id"]
    fake.queue("outline", outline_reply(9))
    res = client.post(f"/api/content/presentations/{presentation_id}/outline/regenerate")
    assert res.status_code == 200
    system = fake.calls[-1]["system"]
    assert prompts.OUTLINE_CHECK_RULES not in system and prompts.OUTLINE_ANYWAY_RULES not in system
    assert "status" not in fake.calls[-1]["schema"].model_fields
