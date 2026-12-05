"""POST /presentations/{id}/script and the background job (spec 6.3), with FakeGateway."""

import asyncio
import io
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api import content_routes
from app.core import config
from app.core.auth import AuthenticatedUser, get_current_user
from app.services.content import script_job, timing
from app.services.content.script_job import GenSlide, cut, fit_slides, in_order, off_budget
from app.services.llm.fake_gateway import FakeGateway
from app.services.content.editor import IMAGES_BUCKET
from app.services.llm.gemini_gateway import GEMINI_429, AIError, ImagePart, get_llm_gateway
from app.services.supabase_gateway import (
    FileMissing, JobRefused, QuotaExceeded, SlidesChanged, StateConflict, SupabaseUnavailable,
)

FIXTURES = Path(__file__).parent / "fixtures" / "gemini"
OUTLINE = json.loads((FIXTURES / "outline.json").read_text("utf-8"))["reply"]["slides"]
RECORDED = json.loads((FIXTURES / "script.json").read_text("utf-8"))["reply"]["slides"]
USER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"


def slide_png(width=1600, height=900) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (width, height), (240, 240, 250)).save(out, "PNG")
    return out.getvalue()


class Store:
    """In-memory stand-in for the SupabaseGateway calls the script job makes."""

    def __init__(self):
        self.presentations = {}
        self.slides = {}
        self.usage = {}
        self.notifications = []
        self.progress = []
        self.refuse = None
        self.save_error = None
        self.extracted = {}
        self.files = {}
        self.on_get = None       # called on each get_presentation, to change state mid-job
        self.profile = {"skill_level": "beginner", "presentation_goals": ["pacing_and_pauses"]}

    def add_deck(self, *, user=USER, status="outline", source="ai", outline=OUTLINE, duration=8):
        deck_id = str(uuid4())
        self.presentations[deck_id] = {
            "id": deck_id, "user_id": user, "title": "Social media and sleep", "topic": "Social media and sleep",
            "audience": "Classmates", "duration_min": duration, "goal": "inform", "tone": "conversational",
            "notes": None, "source": source, "status": status, "job_progress": 0,
            "job_label": None, "job_error": None,
        }
        self.slides[deck_id] = [
            {"id": str(uuid4()), "position": i, "title": s["title"], "bullets": [s["points"]]}
            for i, s in enumerate(outline, 1)
        ]
        return deck_id

    async def get_presentation(self, presentation_id, user_id):
        if self.on_get:
            self.on_get(presentation_id)
        row = self.presentations.get(presentation_id)
        return row if row and row["user_id"] == user_id else None

    async def outline_slides(self, presentation_id):
        return self.slides[presentation_id]

    async def import_slides(self, presentation_id):
        return self.slides[presentation_id]

    async def import_extracted(self, presentation_id):
        return self.extracted.get(presentation_id)

    async def download_file(self, bucket, path):
        if (bucket, path) not in self.files:
            raise FileMissing(path)
        return self.files[(bucket, path)]

    def add_import(self, *, duration=None, notes=None, status="needs_script", extracted=None,
                   render_status="unavailable", images=()):
        """An imported deck: no brief, original bullets of up to 160 characters, speaker notes.
        ``extracted`` is the import's analyzed text; ``images`` the positions with a rendered PNG."""
        deck_id = self.add_deck(source="import", status=status, duration=duration)
        self.presentations[deck_id].update(topic=None, audience=None, goal=None, tone=None,
                                           title="FYP mid evaluation", render_status=render_status)
        notes = notes or [f"Notes for slide {i}." for i in range(1, 10)]
        for slide, note in zip(self.slides[deck_id], notes):
            slide.update(bullets=["Original bullet " + "x" * 120, "Second line"], speaker_notes=note,
                         layout=None, layout_data=None, image_path=None)
        if extracted is not None:
            self.extracted[deck_id] = extracted
        for position in images:
            path = f"{USER}/{deck_id}/{position}.png"
            self.slides[deck_id][position - 1]["image_path"] = path
            self.files[(IMAGES_BUCKET, path)] = slide_png()
        return deck_id

    async def get_prompt_profile(self, user_id):
        return self.profile

    async def start_script_job(self, presentation_id, user_id, **kwargs):
        row = await self.get_presentation(presentation_id, user_id)
        if row is None:
            raise JobRefused("not_found")
        if row["status"] == "generating":
            raise JobRefused("job_in_progress")
        if row["status"] not in ("outline", "failed", "needs_script"):
            raise JobRefused("invalid_state")
        if self.refuse:
            raise QuotaExceeded(self.refuse)
        usage_id = len(self.usage) + 1
        self.usage[usage_id] = {"reserved": kwargs}
        row.update(status="generating", job_progress=5, job_label="Planning timing per slide", job_error=None)
        return usage_id

    async def update_job(self, presentation_id, progress, label):
        self.progress.append((progress, label))
        self.presentations[presentation_id].update(job_progress=progress, job_label=label)

    async def save_script(self, presentation_id, user_id, slides):
        if self.save_error:
            raise self.save_error
        row = self.presentations[presentation_id]
        by_id = {s["id"]: s for s in slides}
        for slide in self.slides[presentation_id]:
            slide.update(by_id[slide["id"]])
        row.update(status="ready", job_progress=100, job_label=None)

    async def fail_script_job(self, presentation_id, user_id, *, code, label):
        row = self.presentations[presentation_id]
        if row["status"] != "generating":
            return False
        row.update(status="failed", job_error=code, job_label=label)
        return True

    async def settle_ai_usage(self, usage_id, **fields):
        self.usage[usage_id].update(fields)

    async def notify(self, user_id, **notification):
        self.notifications.append({"user_id": user_id, **notification})

    async def sweep_stuck_jobs(self, minutes, label):
        return [{"id": "d1", "user_id": USER, "title": "Old deck"}]


def script_reply(n, words=40, layouts=None):
    """A valid reply of n slides, each script ``words`` long (or a list per slide)."""
    words = words if isinstance(words, list) else [words] * n
    layouts = layouts or ["points"] * n
    return {"slides": [
        {"position": i, "layout": layouts[i - 1], "layout_data": {}, "bullets": [f"Bullet {i}"],
         "script": " ".join(["word"] * words[i - 1]), "talking_points": ["One", "Two", "Three"]}
        for i in range(1, n + 1)
    ]}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("USER_DAILY_GENERATIONS", "5")
    config.get_settings.cache_clear()
    from app.main import create_app

    store = Store()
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


def start(client, deck_id):
    # TestClient runs background tasks before returning, so the job has finished.
    return client.post(f"/api/content/presentations/{deck_id}/script")


# -- Happy path ---------------------------------------------------------------

def test_writes_the_script_and_marks_the_deck_ready(api):
    client, store, fake = api
    deck_id = store.add_deck()
    res = start(client, deck_id)
    assert res.status_code == 202, res.text
    assert res.json() == {"status": "generating"}

    deck = store.presentations[deck_id]
    assert (deck["status"], deck["job_progress"]) == ("ready", 100)
    assert store.progress == [(30, "Writing scripts and talking points"), (80, "Checking length against 8 minutes")]
    slides = store.slides[deck_id]
    assert [s["layout"] for s in slides] == [s["layout"] for s in RECORDED]
    assert slides[0]["script"] == RECORDED[0]["script"]
    assert slides[2]["layout_data"]["left"]["heading"] == "What studies link"
    assert slides[4]["layout_data"] == {"quote": RECORDED[4]["layout_data"]["quote"], "label": "The comparison trap"}
    assert slides[3]["layout_data"] == {}
    assert all(3 <= len(s["talking_points"]) <= 5 for s in slides)

    [usage] = store.usage.values()
    assert usage["reserved"]["kind"] == "script"
    assert (usage["status"], usage["counted"], usage["gemini_requests"]) == ("ok", True, 1)
    assert (usage["input_tokens"], usage["output_tokens"]) == (1480, 2210)
    assert [c["kind"] for c in fake.calls] == ["script"]  # 1,094 of 1,120 words: no length fix

    [note] = store.notifications
    assert note == {**note, "kind": "content_ready", "link": f"/presentations/{deck_id}",
                    "title": "Your script for Social media and sleep is ready"}
    assert note["body"].startswith("9 slides, about 8 min.")


def test_the_prompt_has_the_budgets_and_no_personal_details(api):
    client, store, fake = api
    deck_id = store.add_deck()
    start(client, deck_id)
    call = fake.calls[0]
    prompt = call["system"] + "\n" + "\n".join(call["contents"])
    for budget in timing.slide_budgets(1120, 9):
        assert f"Budget: {budget} words." in prompt
    assert "<user_content>Scrolling into the night</user_content>" in prompt
    assert "about 1120 words in total" in prompt
    assert "beginner" in prompt and "pacing and pauses" in prompt
    assert "student@example.com" not in prompt
    assert call["timeout_s"] == 90 and call["thinking_budget"] == 1024


# -- Refusals before the job ----------------------------------------------------

def test_a_running_job_is_409_job_in_progress(api):
    client, store, fake = api
    deck_id = store.add_deck(status="generating")
    res = start(client, deck_id)
    assert (res.status_code, res.json()["code"]) == (409, "job_in_progress")
    assert fake.calls == [] and store.usage == {}


@pytest.mark.parametrize("status", ["ready"])
def test_other_statuses_are_409_invalid_state(api, status):
    client, store, _ = api
    res = start(client, store.add_deck(status=status))
    assert (res.status_code, res.json()["code"]) == (409, "invalid_state")


def import_reply(n, words=40):
    return {"slides": [
        {"position": i, "script": " ".join(["word"] * words), "talking_points": ["One", "Two", "Three"]}
        for i in range(1, n + 1)
    ]}


def prompt_of(call) -> str:
    return call["system"] + "\n" + "\n".join(c for c in call["contents"] if isinstance(c, str))


def import_calls(fake) -> list[dict]:
    return [c for c in fake.calls if c["kind"] == "import_script"]


def images_in(call) -> list[ImagePart]:
    return [c for c in call["contents"] if isinstance(c, ImagePart)]


def section(text: str, position: int) -> str:
    """One slide's part of the import prompt."""
    start = text.index(f"Slide {position} (")
    end = text.find(f"\nSlide {position + 1} (", start)
    return text[start:] if end < 0 else text[start:end]


CARD_BLOCKS = ["01 Listen: English voice + optional camera", "02 Understand: Text, vocal and facial cues",
               "03 Context: Weighted fusion + Dual-RAG", "04 Respond: Guarded English reply + avatar",
               "05 Continue: Insights, wellness, therapist", "EXPECTED BENEFIT · More context-aware support"]
LONG_TEXT = ["Psychological topics are sensitive and need a careful, data-backed approach with expert review",
             "We consulted a practising psychologist and repeated the scope research with her sources"]


def extracted_deck(visual=()):
    """Nine analyzed slides: slide 1 is a grid of cards, the rest are long text."""
    slides = []
    for i in range(1, 10):
        blocks = CARD_BLOCKS if i == 1 else LONG_TEXT
        slides.append({"position": i, "title": f"Slide {i} title", "kicker": f"0{i} · SECTION", "blocks": blocks,
                       "body": "\n".join(blocks), "notes": f"Notes for slide {i}.", "visual": i in visual})
    return slides


def test_an_imported_deck_gets_scripts_and_keeps_its_titles_and_bullets(api):
    client, store, fake = api
    deck_id = store.add_import(duration=8)
    before = [dict(s) for s in store.slides[deck_id]]
    fake.queue("import_script", import_reply(9, words=124))
    res = start(client, deck_id)
    assert res.status_code == 202, res.text

    deck = store.presentations[deck_id]
    assert deck["status"] == "ready"
    for old, new in zip(before, store.slides[deck_id]):
        assert (new["title"], new["bullets"]) == (old["title"], old["bullets"])
        assert new["layout"] is None and new["layout_data"] is None   # no layout keys sent
        assert new["script"].startswith("word") and new["talking_points"] == ["One", "Two", "Three"]
    [usage] = store.usage.values()
    assert usage["reserved"]["kind"] == "import_script"
    assert usage["images_sent"] == 0
    assert [c["kind"] for c in fake.calls] == ["import_script"]
    assert store.progress == [(15, "Reading your slides"), (30, "Writing scripts and talking points"),
                              (80, "Checking length against 8 minutes")]
    assert store.notifications[0]["link"] == f"/presentations/{deck_id}"


def test_the_import_prompt_uses_notes_and_fixed_titles(api):
    client, store, fake = api
    deck_id = store.add_import(duration=None)   # no length chosen: about 1.1 slides a minute
    fake.queue("import_script", import_reply(9))
    start(client, deck_id)
    call = fake.calls[0]
    prompt = prompt_of(call)
    assert "titles and slide text are fixed" in prompt
    assert "Speaker notes: <user_content>Notes for slide 1.</user_content>" in prompt
    assert "Presentation: <user_content>FYP mid evaluation</user_content>" in prompt
    minutes = timing.suggested_minutes(9)
    for i, budget in enumerate(timing.slide_budgets(minutes * 140, 9), 1):
        assert f"Slide {i} (budget {budget} words)." in prompt
    assert (call["temperature"], call["timeout_s"]) == (0.5, 90)


def test_the_import_prompt_sends_every_block_and_the_kicker_not_the_bullets(api):
    client, store, fake = api
    deck_id = store.add_import(duration=8, extracted=extracted_deck())
    fake.queue("import_script", import_reply(9))
    start(client, deck_id)
    first = section(fake.calls[0]["contents"][0], 1)
    assert "Title: <user_content>Slide 1 title</user_content>" in first
    assert "Kicker: <user_content>01 · SECTION</user_content>" in first
    assert "Slide text:\n<user_content>" + "\n".join(CARD_BLOCKS) + "</user_content>" in first   # all 6 blocks
    assert "Original bullet" not in fake.calls[0]["contents"][0]


def test_long_imported_text_is_shortened_in_the_prompt(api):
    client, store, fake = api
    deck_id = store.add_import(duration=8, notes=["n" * 3000] + ["Short."] * 8)
    fake.queue("import_script", import_reply(9))
    start(client, deck_id)
    first = section(fake.calls[0]["contents"][0], 1)
    assert "(text shortened)" in first
    assert first.count("n") < 1600


def test_a_failed_import_job_links_to_the_editor(api):
    client, store, fake = api
    deck_id = store.add_import(duration=8)
    fake.queue("import_script", AIError("ai_unavailable", requests=2))
    start(client, deck_id)
    assert store.presentations[deck_id]["status"] == "failed"
    assert store.notifications[0]["link"] == f"/presentations/{deck_id}"


# -- Slide images in the import script (spec 7.2) --------------------------------------

def test_slides_that_need_it_go_with_their_image(api):
    client, store, fake = api
    # Images exist for every slide, but only the card grid (slide 1) and the diagram
    # slide (4) need one; the other slides' text says enough.
    deck_id = store.add_import(duration=8, extracted=extracted_deck(visual=(4,)), render_status="done",
                               images=range(1, 10))
    fake.queue("import_script", import_reply(9))
    start(client, deck_id)
    [call] = import_calls(fake)
    assert call["media_resolution"] == "MEDIA_RESOLUTION_LOW"
    labels = [c for c in call["contents"][1:] if isinstance(c, str)]
    assert labels == ["Image of slide 1:", "Image of slide 4:"]
    sent = images_in(call)
    assert len(sent) == 2 and all(i.mime_type == "image/png" for i in sent)
    from PIL import Image
    assert Image.open(io.BytesIO(sent[0].data)).size == (1024, 576)      # downscaled from 1,600 px
    assert "the image is the ground truth for layout and reading order" in call["system"]
    assert "image attached" in section(call["contents"][0], 1)
    assert "image attached" not in section(call["contents"][0], 2)
    [usage] = store.usage.values()
    assert (usage["status"], usage["images_sent"]) == ("ok", 2)


def test_no_images_at_all_is_a_plain_text_request(api):
    client, store, fake = api
    deck_id = store.add_import(duration=8, extracted=extracted_deck(visual=(4,)), render_status="failed")
    fake.queue("import_script", import_reply(9))
    start(client, deck_id)
    [call] = import_calls(fake)
    assert len(call["contents"]) == 1 and call["media_resolution"] is None
    assert "ground truth" not in call["system"]
    assert store.presentations[deck_id]["status"] == "ready"
    assert next(iter(store.usage.values()))["images_sent"] == 0


def test_the_job_waits_for_images_still_rendering(api, monkeypatch):
    client, store, fake = api
    monkeypatch.setattr(script_job, "IMAGE_POLL_S", 0.01)
    deck_id = store.add_import(duration=8, extracted=extracted_deck(), render_status="rendering", images=[1])
    polls = []

    def finish(pid):
        polls.append(pid)
        if len(polls) == 4:   # the route, the job's load, then two polls
            store.presentations[pid]["render_status"] = "done"

    store.on_get = finish
    fake.queue("import_script", import_reply(9))
    start(client, deck_id)
    assert len(images_in(import_calls(fake)[0])) == 1


def test_images_too_slow_mean_text_only(api, monkeypatch):
    client, store, fake = api
    monkeypatch.setattr(script_job, "IMAGE_POLL_S", 0.01)
    monkeypatch.setattr(script_job, "IMAGE_WAIT_S", 0.05)
    deck_id = store.add_import(duration=8, extracted=extracted_deck(), render_status="rendering", images=[1])
    fake.queue("import_script", import_reply(9))
    start(client, deck_id)
    assert images_in(import_calls(fake)[0]) == [] and store.presentations[deck_id]["status"] == "ready"


def test_a_missing_image_file_is_left_out(api):
    client, store, fake = api
    deck_id = store.add_import(duration=8, extracted=extracted_deck(visual=(4,)), render_status="done",
                               images=[1, 4])
    store.files.pop((IMAGES_BUCKET, store.slides[deck_id][0]["image_path"]))
    fake.queue("import_script", import_reply(9))
    start(client, deck_id)
    [call] = import_calls(fake)
    assert [c for c in call["contents"][1:] if isinstance(c, str)] == ["Image of slide 4:"]
    assert "image attached" not in section(call["contents"][0], 1)


def test_a_429_with_images_retries_once_without_them(api):
    client, store, fake = api
    deck_id = store.add_import(duration=8, extracted=extracted_deck(visual=(4,)), render_status="done",
                               images=[1, 4])
    fake.queue("import_script", AIError("ai_busy", requests=1, reason=GEMINI_429), import_reply(9))
    start(client, deck_id)
    first, second = import_calls(fake)
    assert len(images_in(first)) == 2
    assert images_in(second) == [] and second["media_resolution"] is None
    assert "ground truth" not in second["system"] and "image attached" not in second["contents"][0]
    assert store.presentations[deck_id]["status"] == "ready"
    [usage] = store.usage.values()
    assert (usage["status"], usage["gemini_requests"], usage["images_sent"]) == ("ok", 2, 0)


def test_a_second_429_gives_up_busy_and_refunds(api):
    client, store, fake = api
    deck_id = store.add_import(duration=8, extracted=extracted_deck(), render_status="done", images=[1])
    fake.queue("import_script", AIError("ai_busy", requests=1, reason=GEMINI_429),
               AIError("ai_busy", requests=1, reason=GEMINI_429))
    start(client, deck_id)
    assert len(import_calls(fake)) == 2
    deck = store.presentations[deck_id]
    assert (deck["status"], deck["job_error"]) == ("failed", "ai_busy")
    [usage] = store.usage.values()
    assert (usage["status"], usage["counted"], usage["gemini_requests"]) == ("busy", False, 2)


def test_a_429_without_images_or_from_our_own_limiter_is_not_retried(api):
    client, store, fake = api
    text_only = store.add_import(duration=8, extracted=extracted_deck())
    fake.queue("import_script", AIError("ai_busy", requests=1, reason=GEMINI_429))
    start(client, text_only)
    with_images = store.add_import(duration=8, extracted=extracted_deck(), render_status="done", images=[1])
    fake.queue("import_script", AIError("ai_busy", requests=0, reason="per-minute limit"))
    start(client, with_images)
    assert len(import_calls(fake)) == 2
    assert store.presentations[text_only]["status"] == store.presentations[with_images]["status"] == "failed"


def test_someone_elses_deck_is_404(api):
    client, store, _ = api
    res = start(client, store.add_deck(user=OTHER))
    assert (res.status_code, res.json()["code"]) == (404, "not_found")


def test_a_non_uuid_id_is_422(api):
    client, _, _ = api
    assert start(client, "not-a-uuid").status_code == 422


def test_out_of_generations_is_429_and_the_status_is_unchanged(api):
    client, store, fake = api
    store.refuse = "user"
    deck_id = store.add_deck(status="failed")
    res = start(client, deck_id)
    body = res.json()
    assert (res.status_code, body["code"], body["bucket"]) == (429, "ai_quota_exceeded", "generation")
    assert "resets_at" in body and res.headers["Retry-After"]
    assert store.presentations[deck_id]["status"] == "failed"
    assert fake.calls == []


# -- Failures in the job ----------------------------------------------------------

@pytest.mark.parametrize("code,usage_status", [
    ("ai_unavailable", "error"), ("ai_busy", "busy"), ("content_blocked", "blocked"), ("ai_bad_output", "error"),
])
def test_a_gemini_failure_fails_the_job_and_refunds(api, code, usage_status):
    client, store, fake = api
    fake.queue("script", AIError(code, requests=2))
    deck_id = store.add_deck()
    assert start(client, deck_id).status_code == 202

    deck = store.presentations[deck_id]
    assert (deck["status"], deck["job_error"]) == ("failed", code)
    assert deck["job_label"] == script_job.JOB_MESSAGES[code]
    [usage] = store.usage.values()
    assert (usage["counted"], usage["status"], usage["gemini_requests"]) == (False, usage_status, 2)
    [note] = store.notifications
    assert note["kind"] == "content_failed" and note["link"] == f"/presentations/{deck_id}/outline"
    assert "didn't use one of your AI generations" in note["body"]


def test_the_wrong_number_of_slides_is_bad_output(api):
    client, store, fake = api
    fake.queue("script", script_reply(8))  # the outline has 9
    deck_id = store.add_deck()
    start(client, deck_id)
    assert store.presentations[deck_id]["job_error"] == "ai_bad_output"
    assert store.slides[deck_id][0].get("script") is None


def test_slides_changed_during_the_job_fails_it(api):
    client, store, _ = api
    store.save_error = SlidesChanged("x")
    deck_id = store.add_deck()
    start(client, deck_id)
    deck = store.presentations[deck_id]
    assert (deck["status"], deck["job_error"]) == ("failed", "slides_changed")
    assert "outline changed" in deck["job_label"]


def test_a_swept_job_only_releases_its_reservation(api):
    client, store, _ = api
    store.save_error = StateConflict("x")
    deck_id = store.add_deck()
    start(client, deck_id)
    [usage] = store.usage.values()
    assert usage["counted"] is False
    assert store.notifications == []


def test_the_database_going_away_fails_the_job(api):
    client, store, _ = api
    store.save_error = SupabaseUnavailable("down")
    deck_id = store.add_deck()
    start(client, deck_id)
    assert store.presentations[deck_id]["job_error"] == "service_unavailable"
    assert list(store.usage.values())[0]["counted"] is False


def test_a_job_past_its_deadline_fails(api, monkeypatch):
    client, store, fake = api

    async def slow(**kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(script_job, "WRITE_DEADLINE_S", 0.05)
    monkeypatch.setattr(fake, "generate_json", slow)
    deck_id = store.add_deck()
    start(client, deck_id)
    assert store.presentations[deck_id]["job_error"] == "ai_unavailable"


# -- Length check (spec 6.1) ------------------------------------------------------

def three_slide_outline():
    return [{"title": f"Slide {i}", "points": f"Point {i}"} for i in range(1, 4)]


def test_a_short_script_gets_one_fix_for_the_slides_that_are_off(api):
    # 2 minutes = 280 words over 3 slides: budgets 82, 117, 81.
    client, store, fake = api
    deck_id = store.add_deck(outline=three_slide_outline(), duration=2)
    fake.queue("script", script_reply(3, [82, 40, 81]))  # 203 words, only slide 2 off
    fake.queue("script_fix", {"slides": [
        {"position": 2, "script": " ".join(["new"] * 117), "talking_points": ["A", "B", "C"]},
    ]})
    start(client, deck_id)

    assert [c["kind"] for c in fake.calls] == ["script", "script_fix"]
    fix_prompt = "\n".join(fake.calls[1]["contents"])
    assert "Slide 2." in fix_prompt and "Now 40 words, needs about 117" in fix_prompt
    assert "Slide 1." not in fix_prompt
    slides = store.slides[deck_id]
    assert timing.word_count(slides[1]["script"]) == 117 and slides[1]["talking_points"] == ["A", "B", "C"]
    assert timing.word_count(slides[0]["script"]) == 82
    assert list(store.usage.values())[0]["gemini_requests"] == 2


def test_a_failed_fix_keeps_the_first_script(api):
    client, store, fake = api
    deck_id = store.add_deck(outline=three_slide_outline(), duration=2)
    fake.queue("script", script_reply(3, [82, 40, 81]))
    fake.queue("script_fix", AIError("ai_unavailable", requests=2))
    start(client, deck_id)
    assert store.presentations[deck_id]["status"] == "ready"
    assert timing.word_count(store.slides[deck_id][1]["script"]) == 40
    usage = list(store.usage.values())[0]
    assert (usage["counted"], usage["gemini_requests"]) == (True, 3)


def test_a_fix_that_makes_it_worse_is_dropped(api):
    client, store, fake = api
    deck_id = store.add_deck(outline=three_slide_outline(), duration=2)
    fake.queue("script", script_reply(3, [82, 40, 81]))
    fake.queue("script_fix", {"slides": [
        {"position": 2, "script": " ".join(["new"] * 25), "talking_points": ["A", "B", "C"]},
    ]})
    start(client, deck_id)
    assert timing.word_count(store.slides[deck_id][1]["script"]) == 40


def test_a_fix_for_the_wrong_slides_is_bad_output_and_ignored(api):
    client, store, fake = api
    deck_id = store.add_deck(outline=three_slide_outline(), duration=2)
    fake.queue("script", script_reply(3, [82, 40, 81]))
    fake.queue("script_fix", {"slides": [
        {"position": 1, "script": " ".join(["new"] * 90), "talking_points": ["A", "B", "C"]},
    ]})
    start(client, deck_id)
    assert store.presentations[deck_id]["status"] == "ready"
    assert timing.word_count(store.slides[deck_id][0]["script"]) == 82


# -- Fitting the reply (spec 6.13) -------------------------------------------------

def gen(layout="points", position=1, **over):
    data = {"position": position, "layout": layout, "layout_data": None, "bullets": ["A bullet"],
            "script": "A script that is long enough to pass.", "talking_points": ["One", "Two", "Three"], **over}
    return GenSlide.model_validate(data)


def test_cut_stops_at_a_word_and_stays_within_the_limit():
    assert cut("Short enough", 60) == "Short enough"
    long = "Turn off notifications, set screen time limits, and hang out in person more often"
    out = cut(long, 60)
    assert len(out) <= 60 and out.endswith("…") and not out[:-1].endswith(" ")
    assert out.startswith("Turn off notifications, set screen time limits, and")
    assert cut("x" * 100, 10) == "x" * 9 + "…"
    assert cut("  spaced   out  ", 60) == "spaced out"


def test_first_is_title_last_is_closing_with_defaults():
    slides = fit_slides([gen("points", 1), gen("title", 2), gen("statement", 3, bullets=["Final ask"])],
                        audience="Classmates", duration_min=4)
    assert [s["layout"] for s in slides] == ["title", "points", "closing"]
    assert slides[0]["layout_data"] == {"subtitle": "Classmates · 4 min"}
    assert slides[2]["layout_data"] == {"cta": "Final ask", "sign_off": "Thank you · Questions?"}
    assert slides[1]["layout_data"] == {}


def test_statements_are_limited_to_one_per_five_slides():
    layouts = ["title"] + ["statement"] * 8 + ["closing"]
    slides = fit_slides([gen(l, i + 1) for i, l in enumerate(layouts)], audience="A", duration_min=9)
    assert [s["layout"] for s in slides].count("statement") == 2
    assert slides[1]["layout_data"] == {"quote": "A bullet"}


def test_sections_only_in_decks_of_ten_or_more_and_at_most_three():
    small = fit_slides([gen("title", 1), gen("section", 2), gen("points", 3)], audience="A", duration_min=3)
    assert small[1]["layout"] == "points"
    layouts = ["title"] + ["section"] * 9 + ["closing"]
    big = fit_slides([gen(l, i + 1) for i, l in enumerate(layouts)], audience="A", duration_min=10)
    assert [s["layout"] for s in big].count("section") == 3


def test_two_column_needs_both_columns():
    full = {"left": {"heading": "Pros" * 10, "items": ["a" * 80, "b", "c", "d"]}, "right": {"heading": "Cons", "items": ["x"]}}
    slides = fit_slides([gen("title", 1), gen("two_column", 2, layout_data=full),
                         gen("two_column", 3, layout_data={"left": {"heading": "L", "items": ["a"]}}),
                         gen("closing", 4)], audience="A", duration_min=4)
    assert slides[1]["layout"] == "two_column"
    left = slides[1]["layout_data"]["left"]
    assert len(left["heading"]) <= 30 and len(left["items"]) == 3 and len(left["items"][0]) <= 70
    assert slides[2]["layout"] == "points" and slides[2]["layout_data"] == {}


def test_over_long_text_is_cut_and_extra_items_dropped():
    s = gen("points", 2, bullets=["b" * 120] * 7, talking_points=["Turn off notifications and set screen time limits now"] * 6)
    [_, fitted, _] = fit_slides([gen("title", 1), s, gen("closing", 3)], audience="A", duration_min=3)
    assert len(fitted["bullets"]) == 5 and all(len(b) <= 90 for b in fitted["bullets"])
    assert len(fitted["talking_points"]) == 5 and all(len(p) <= 60 for p in fitted["talking_points"])


def test_layout_fields_for_other_layouts_are_dropped():
    s = gen("points", 2, layout_data={"quote": "stray", "subtitle": "stray"})
    [_, fitted, _] = fit_slides([gen("title", 1), s, gen("closing", 3)], audience="A", duration_min=3)
    assert fitted["layout_data"] == {}


def test_missing_parts_are_rejected_for_a_retry():
    with pytest.raises(ValueError):
        gen(talking_points=["One", " ", ""])
    with pytest.raises(ValueError):
        gen(bullets=["  "])
    with pytest.raises(ValueError):
        gen(script="Too short")


def test_slides_are_matched_by_position_when_they_can_be():
    shuffled = [gen(position=2, script="Second script, long enough."), gen(position=1, script="First script, long enough.")]
    assert [s.position for s in in_order(shuffled)] == [1, 2]
    odd = [gen(position=0, script="First script, long enough."), gen(position=0, script="Second script, long enough.")]
    assert [s.script for s in in_order(odd)] == ["First script, long enough.", "Second script, long enough."]


def test_off_budget_only_when_the_deck_is_outside_fifteen_percent():
    budgets = [82, 117, 81]
    near = [{"script": " ".join(["w"] * n)} for n in (70, 130, 70)]   # 270 of 280
    assert off_budget(near, budgets, 280) == []
    far = [{"script": " ".join(["w"] * n)} for n in (82, 40, 81)]    # 203 of 280
    assert off_budget(far, budgets, 280) == [1]


# -- Stuck jobs -------------------------------------------------------------------

def test_the_sweep_notifies_each_swept_deck():
    store = Store()
    assert asyncio.run(script_job.sweep_stuck_jobs(store)) == 1
    [note] = store.notifications
    assert note["kind"] == "content_failed" and note["link"] == "/presentations/d1/outline"
    assert "interrupted" in note["body"]


def test_the_app_does_not_sweep_in_tests():
    assert config.Settings().job_sweep_enabled is False
