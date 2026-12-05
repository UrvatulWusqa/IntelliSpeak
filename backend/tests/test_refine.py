"""AI chat refinement and points refresh (spec 6.4, 6.6), with FakeGateway."""

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api import content_routes
from app.core import config
from app.core.auth import AuthenticatedUser, get_current_user
from app.schemas.content import Proposal, Selection
from app.services.content import refine
from app.services.content.refine import NO_MATCH, fit_proposal, loose_match, resolve_selection, unique_span, utf16_index
from app.services.llm.fake_gateway import FakeGateway
from app.services.llm.gemini_gateway import AIError, get_llm_gateway
from app.api.errors import AppError
from app.services.supabase_gateway import JobRefused, QuotaExceeded, SupabaseUnavailable

FIXTURES = Path(__file__).parent / "fixtures" / "gemini"
USER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
SCRIPT = "Think about bed. One video turns into ten.\nThat is why mornings feel hard."


def slide(**over):
    return {"title": "Sleep and attention", "bullets": ["Late scrolling", "Less sleep"], "script": SCRIPT, **over}


# -- Matching -------------------------------------------------------------------------

@pytest.mark.parametrize("text, needle, expected", [
    ("abcab", "ab", None), ("xaby", "ab", (1, 3)), ("aaa", "aa", None), ("abc", "", None), ("abc", "zz", None),
])
def test_unique_span(text, needle, expected):
    assert unique_span(text, needle) == expected


def test_loose_match_finds_the_exact_passage_across_line_breaks():
    assert loose_match(SCRIPT, "ten. That is") == "ten.\nThat is"
    assert loose_match("a b a b", "a b") is None


def test_utf16_offsets_count_emoji_as_two():
    text = "Hi 👋 there"
    assert utf16_index(text, 3) == 3
    assert utf16_index(text, 5) == 4  # after the emoji
    assert utf16_index(text, 4) is None  # inside it
    assert utf16_index(text, 11) == len(text)
    assert utf16_index(text, 12) is None


def test_resolve_selection_checks_the_text():
    text = "Hi 👋 there friend"
    assert resolve_selection(text, Selection(start=6, end=11, text="there")) == (5, 10)
    with pytest.raises(AppError) as exc:
        resolve_selection(text, Selection(start=6, end=11, text="thing"))
    assert exc.value.code == "proposal_stale"


# -- Proposal checks --------------------------------------------------------------------

def check(field, before, after, span=None, **over):
    return fit_proposal(Proposal(field=field, before=before, after=after), slide(**over), span)


def test_a_script_passage_found_once_is_accepted():
    assert check("script", "One video turns into ten.", "One clip becomes ten.") == (
        {"field": "script", "before": "One video turns into ten.", "after": "One clip becomes ten."}, None)


def test_a_script_passage_with_changed_whitespace_is_matched_to_the_exact_text():
    proposal, _ = check("script", "ten. That is why", "ten. So")
    assert proposal["before"] == "ten.\nThat is why"


def test_a_missing_or_repeated_passage_is_rejected():
    assert check("script", "Not in the script.", "x")[0] is None
    assert check("script", "bed.", "x", script="bed. bed.")[0] is None


def test_with_a_selection_the_change_must_be_inside_it():
    span = (0, 16)  # "Think about bed."
    assert check("script", "about bed", "about sleep", span)[0] is not None
    assert check("script", "One video", "One clip", span)[0] is None
    assert check("title", "Sleep and attention", "Sleep", span)[0] is None


def test_title_and_bullets_must_match_whole():
    assert check("title", "Sleep and attention ", " Sleep and focus ")[0] == {
        "field": "title", "before": "Sleep and attention", "after": "Sleep and focus"}
    assert check("title", "Sleep", "Rest")[0] is None
    assert check("bullets", "Late scrolling\nLess sleep", "• Late scrolling\n\nLess sleep\nWorse focus")[0] == {
        "field": "bullets", "before": "Late scrolling\nLess sleep", "after": "• Late scrolling\nLess sleep\nWorse focus"}
    assert check("bullets", "Late scrolling", "x")[0] is None


def test_script_only_refuses_title_and_bullets():
    slide = {"title": "Sleep and attention", "bullets": ["Late scrolling", "Less sleep"], "script": "One. Two."}
    for field, before in (("title", "Sleep and attention"), ("bullets", "Late scrolling\nLess sleep")):
        out, reason = fit_proposal(Proposal(field=field, before=before, after="Other"), slide, None, script_only=True)
        assert out is None and "only its script" in reason
    out, _ = fit_proposal(Proposal(field="script", before="Two.", after="Three."), slide, None, script_only=True)
    assert out == {"field": "script", "before": "Two.", "after": "Three."}


def test_limits_and_no_op_changes_are_rejected():
    assert check("title", "Sleep and attention", "x" * 151)[0] is None
    assert check("bullets", "Late scrolling\nLess sleep", "\n".join(["a"] * 6))[0] is None
    assert check("bullets", "Late scrolling\nLess sleep", "y" * 91)[0] is None
    assert check("script", "Think about bed.", "z" * 4000)[0] is None
    assert check("script", "Think about bed.", "Think about bed.")[0] is None


# -- Routes -------------------------------------------------------------------------------

class Store:
    def __init__(self):
        self.presentations, self.slides, self.messages, self.usage = {}, {}, {}, {}
        self.saved = []
        self.refuse = None
        self.down = False
        self.apply_result = None
        self.points_error = None

    def add(self, *, user=USER, status="ready", script=SCRIPT, n=3, source="ai"):
        deck_id = str(uuid4())
        self.presentations[deck_id] = {"id": deck_id, "user_id": user, "title": "Sleep", "topic": "Social media and sleep",
                                       "audience": "Classmates", "goal": "inform", "tone": "conversational",
                                       "status": status, "source": source}
        ids = []
        for i in range(1, n + 1):
            sid = str(uuid4())
            self.slides[sid] = {"id": sid, "presentation_id": deck_id, "user_id": user, "position": i,
                                "title": f"Slide {i}", "bullets": ["Late scrolling", "Less sleep"], "script": script,
                                "talking_points": ["a", "b", "c"], "points_stale": True}
            ids.append(sid)
        return ids

    async def get_slide(self, slide_id, user_id):
        if self.down:
            raise SupabaseUnavailable("down")
        row = self.slides.get(slide_id)
        return dict(row) if row and row["user_id"] == user_id else None

    async def get_presentation(self, presentation_id, user_id):
        row = self.presentations.get(presentation_id)
        return row if row and row["user_id"] == user_id else None

    async def slide_titles(self, presentation_id):
        rows = [s for s in self.slides.values() if s["presentation_id"] == presentation_id]
        return sorted(rows, key=lambda s: s["position"])

    async def refine_history(self, slide_id, user_id, limit):
        return [m for m in self.messages.values() if m["slide_id"] == slide_id][-limit:]

    async def reserve_ai_quota(self, **kwargs):
        if self.refuse:
            raise QuotaExceeded(self.refuse)
        usage_id = len(self.usage) + 1
        self.usage[usage_id] = {"reserved": kwargs}
        return usage_id

    async def settle_ai_usage(self, usage_id, **fields):
        self.usage[usage_id].update(fields)

    async def save_refine_exchange(self, slide_id, user_id, user_msg, assistant_msg, sent_at):
        if slide_id not in self.slides:
            raise JobRefused("not_found")
        self.saved.append((user_msg, assistant_msg))
        rows = []
        for role, msg in (("user", user_msg), ("assistant", assistant_msg)):
            mid = str(uuid4())
            row = {"id": mid, "slide_id": slide_id, "role": role, "content": msg["content"],
                   "selection": msg.get("selection"), "proposal": msg.get("proposal"),
                   "proposal_state": "pending" if msg.get("proposal") else None}
            self.messages[mid] = row
            rows.append(row)
        return rows

    async def apply_refine_proposal(self, message_id, user_id):
        return self.apply_result

    async def get_refine_message(self, message_id, user_id):
        return self.messages.get(message_id)

    async def discard_proposal(self, message_id, user_id):
        row = self.messages.get(message_id)
        if row and row["proposal_state"] == "pending":
            row["proposal_state"] = "discarded"
            return True
        return False

    async def save_points(self, slide_id, user_id, points, script):
        if self.points_error:
            raise self.points_error
        self.slides[slide_id].update(talking_points=points, points_stale=False)
        return "rev-1"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    config.get_settings.cache_clear()
    from app.main import create_app

    store = Store()
    gateway = FakeGateway(fixtures_dir=FIXTURES)
    app = create_app()
    user = AuthenticatedUser(id=USER, email="student@example.com", role="authenticated", claims={})
    app.dependency_overrides[content_routes.get_content_store] = lambda: store
    app.dependency_overrides[get_llm_gateway] = lambda: gateway
    app.dependency_overrides[get_current_user] = lambda: user
    monkeypatch.setattr("app.core.auth.verify_supabase_token", lambda token, settings=None: user)
    yield TestClient(app, headers={"Authorization": "Bearer test-token"}), store, gateway
    config.get_settings.cache_clear()


def send(client, slide_id, message="Make it shorter", selection=None):
    body = {"message": message}
    if selection:
        body["selection"] = selection
    return client.post(f"/api/content/slides/{slide_id}/refine", json=body)


PROPOSAL = {"field": "script", "before": "One video turns into ten.", "after": "One clip becomes ten."}


def test_a_reply_with_a_proposal_is_saved_and_counted(api):
    client, store, gateway = api
    first, second, _ = store.add()
    gateway.queue("refine", {"reply": "Shorter now.", "proposal": PROPOSAL})
    res = send(client, second)
    assert res.status_code == 200
    body = res.json()
    assert body["user_message"]["content"] == "Make it shorter"
    assert body["assistant_message"]["proposal"] == PROPOSAL
    assert body["assistant_message"]["proposal_state"] == "pending"
    usage = store.usage[1]
    assert usage["reserved"]["kind"] == "refine" and usage["counted"] is True and usage["gemini_requests"] == 1
    call = gateway.calls[0]
    assert call["model"] == "gemini-3.5-flash-lite" and call["temperature"] == 0.4 and call["timeout_s"] == 30
    prompt = call["contents"][0]
    assert "This is slide 2 of 3." in prompt and "Previous slide: <user_content>Slide 1" in prompt
    assert "Next slide: <user_content>Slide 3" in prompt and "<user_content>Make it shorter</user_content>" in prompt


def test_a_question_without_a_proposal(api):
    client, store, _ = api
    slide_id = store.add()[0]
    res = send(client, slide_id)
    assert res.json()["assistant_message"]["proposal"] is None  # the recorded fixture asks a question


def test_an_unmatched_proposal_gets_one_corrective_call(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    gateway.queue("refine", {"reply": "Done.", "proposal": {**PROPOSAL, "before": "One video becomes ten."}},
                  {"reply": "Fixed it.", "proposal": PROPOSAL})
    body = send(client, slide_id).json()
    assert body["assistant_message"]["content"] == "Fixed it."
    assert body["assistant_message"]["proposal"] == PROPOSAL
    assert "could not be used" in gateway.calls[1]["contents"][-1]
    assert store.usage[1]["gemini_requests"] == 2 and store.usage[1]["counted"] is True


def test_imported_slides_only_take_script_changes(api):
    client, store, gateway = api
    slide_id = store.add(source="import")[0]
    title_change = {"field": "title", "before": "Slide 1", "after": "A better title"}
    gateway.queue("refine", {"reply": "New title.", "proposal": title_change},
                  {"reply": "Shorter now.", "proposal": PROPOSAL})
    body = send(client, slide_id).json()
    assert body["assistant_message"]["proposal"] == PROPOSAL
    system = gateway.calls[0]["system"]
    assert "title and bullets are fixed" in system
    fix = gateway.calls[1]["contents"][-1]
    assert "only its script can change" in fix and "Current script" in fix


def test_ai_decks_do_not_get_the_imported_rule(api):
    client, store, gateway = api
    gateway.queue("refine", {"reply": "Sure.", "proposal": None})
    send(client, store.add()[0])
    assert "title and bullets are fixed" not in gateway.calls[0]["system"]


def test_a_proposal_still_unmatched_is_dropped_but_the_reply_kept(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    bad = {"reply": "Done.", "proposal": {**PROPOSAL, "before": "Nowhere."}}
    gateway.queue("refine", bad, bad)
    body = send(client, slide_id).json()
    assert body["assistant_message"]["content"] == f"Done. {NO_MATCH}"
    assert body["assistant_message"]["proposal"] is None
    assert store.usage[1]["counted"] is True


def test_a_failed_corrective_call_keeps_the_first_reply(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    gateway.queue("refine", {"reply": "Done.", "proposal": {**PROPOSAL, "before": "Nowhere."}},
                  AIError("ai_unavailable", requests=2))
    body = send(client, slide_id).json()
    assert body["assistant_message"]["proposal"] is None
    assert store.usage[1]["gemini_requests"] == 3


def test_an_ai_failure_saves_nothing_and_refunds(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    gateway.queue("refine", AIError("ai_unavailable", requests=2))
    res = send(client, slide_id)
    assert (res.status_code, res.json()["code"]) == (503, "ai_unavailable")
    assert store.saved == []
    assert store.usage[1]["counted"] is False and store.usage[1]["gemini_requests"] == 2


def test_a_selection_is_checked_and_sent(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    gateway.queue("refine", {"reply": "Shorter.", "proposal": {"field": "script", "before": "about bed", "after": "bed"}})
    res = send(client, slide_id, selection={"start": 0, "end": 16, "text": "Think about bed."})
    assert res.status_code == 200
    assert res.json()["user_message"]["selection"] == {"start": 0, "end": 16, "text": "Think about bed."}
    assert "selected this part of the script; change only text inside it: <user_content>Think about bed." in (
        gateway.calls[0]["contents"][0])


def test_a_changed_selection_is_refused_before_any_use(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    res = send(client, slide_id, selection={"start": 0, "end": 5, "text": "Other"})
    assert (res.status_code, res.json()["code"]) == (409, "proposal_stale")
    assert store.usage == {} and gateway.calls == []


def test_history_is_sent_as_context(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    gateway.queue("refine", {"reply": "Shorter.", "proposal": PROPOSAL}, {"reply": "Sure.", "proposal": None})
    send(client, slide_id)
    send(client, slide_id, "Now simpler words")
    prompt = gateway.calls[1]["contents"][0]
    assert "Speaker: <user_content>Make it shorter</user_content>" in prompt
    assert "You: Shorter. (Proposed a change to the script; not applied yet.)" in prompt


def test_refine_refusals(api):
    client, store, _ = api
    theirs = store.add(user=OTHER)[0]
    assert send(client, theirs).status_code == 404
    busy = store.add(status="generating")[0]
    assert send(client, busy).json()["code"] == "job_in_progress"
    mine = store.add()[0]
    store.refuse = "user"
    res = send(client, mine)
    assert (res.status_code, res.json()["code"]) == (429, "ai_quota_exceeded")


@pytest.mark.parametrize("body", [
    {"message": "   "}, {"message": "x" * 501},
    {"message": "Hi", "selection": {"start": 5, "end": 5, "text": "x"}},
])
def test_refine_validation(api, body):
    client, store, _ = api
    res = client.post(f"/api/content/slides/{store.add()[0]}/refine", json=body)
    assert (res.status_code, res.json()["code"]) == (422, "validation_error")


def test_apply_returns_the_updated_slide(api):
    client, store, _ = api
    slide_id = store.add()[0]
    store.apply_result = {"result": "applied", "slide_id": slide_id, "revision_id": "rev-9"}
    res = client.post(f"/api/content/refine/{uuid4()}/apply")
    assert res.status_code == 200
    assert res.json()["revision_id"] == "rev-9" and res.json()["slide"]["id"] == slide_id


@pytest.mark.parametrize("result, status, code", [
    ("stale", 409, "proposal_stale"), ("not_found", 404, "not_found"), ("invalid_state", 409, "invalid_state"),
])
def test_apply_refusals(api, result, status, code):
    client, store, _ = api
    store.apply_result = {"result": result}
    res = client.post(f"/api/content/refine/{uuid4()}/apply")
    assert (res.status_code, res.json()["code"]) == (status, code)


def test_discard(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    gateway.queue("refine", {"reply": "Shorter.", "proposal": PROPOSAL})
    message = send(client, slide_id).json()["assistant_message"]["id"]
    assert client.post(f"/api/content/refine/{message}/discard").status_code == 204
    assert client.post(f"/api/content/refine/{message}/discard").json()["code"] == "invalid_state"
    assert client.post(f"/api/content/refine/{uuid4()}/discard").status_code == 404


def test_points_refresh_saves_and_counts(api):
    client, store, gateway = api
    slide_id = store.add()[0]
    res = client.post(f"/api/content/slides/{slide_id}/points/refresh")
    assert res.status_code == 200
    body = res.json()
    assert len(body["talking_points"]) == 4 and body["points_stale"] is False and body["revision_id"] == "rev-1"
    assert store.usage[1]["reserved"]["kind"] == "points" and store.usage[1]["counted"] is True
    assert gateway.calls[0]["contents"][0].startswith("Script: <user_content>Think about bed.")


def test_points_refresh_needs_a_script(api):
    client, store, gateway = api
    slide_id = store.add(script="  ")[0]
    res = client.post(f"/api/content/slides/{slide_id}/points/refresh")
    assert (res.status_code, res.json()["code"]) == (409, "invalid_state")
    assert gateway.calls == []


def test_a_failed_points_save_is_refunded(api):
    client, store, _ = api
    slide_id = store.add()[0]
    store.points_error = JobRefused("invalid_state")
    res = client.post(f"/api/content/slides/{slide_id}/points/refresh")
    assert (res.status_code, res.json()["code"]) == (409, "invalid_state")
    assert store.usage[1]["counted"] is False
