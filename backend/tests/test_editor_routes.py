"""Export, restore and delete (spec 5.1, 6.8, FR2.3.6)."""

from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pptx import Presentation

from app.api import content_routes
from app.core import config
from app.core.auth import AuthenticatedUser, get_current_user
from app.services.supabase_gateway import FileMissing, JobRefused, SupabaseUnavailable

USER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"


def pptx_bytes(n=2):
    prs = Presentation()
    for i in range(n):
        prs.slides.add_slide(prs.slide_layouts[1]).shapes.title.text = f"Imported {i + 1}"
    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()


class Store:
    def __init__(self):
        self.presentations, self.slides, self.files = {}, {}, {}
        self.removed, self.deleted = [], []
        self.restore_error = None
        self.down = False

    def add(self, *, user=USER, status="ready", source="ai", original_path=None, images=()):
        deck_id = str(uuid4())
        self.presentations[deck_id] = {"id": deck_id, "user_id": user, "title": "Sleep & focus: a talk", "status": status,
                                       "source": source, "theme": "indigo", "audience": "Classmates", "duration_min": 5,
                                       "original_path": original_path}
        self.slides[deck_id] = [
            {"id": str(uuid4()), "position": i, "title": f"Slide {i}", "bullets": ["A point"], "script": f"Script {i}",
             "layout": "points" if source == "ai" else None, "layout_data": {}, "image_path": images[i - 1] if images else None}
            for i in (1, 2)
        ]
        return deck_id

    async def get_presentation(self, presentation_id, user_id):
        row = self.presentations.get(presentation_id)
        return row if row and row["user_id"] == user_id else None

    async def export_slides(self, presentation_id):
        if self.down:
            raise SupabaseUnavailable("down")
        return self.slides[presentation_id]

    async def download_file(self, bucket, path):
        if path not in self.files:
            raise FileMissing(path)
        return self.files[path]

    async def restore_slide_revision(self, slide_id, revision_id, user_id):
        if self.restore_error:
            raise self.restore_error
        return "rev-new"

    async def get_slide(self, slide_id, user_id):
        return {"id": slide_id, "title": "Restored"}

    async def remove_files(self, bucket, paths):
        if self.down:
            raise SupabaseUnavailable("down")
        self.removed.append((bucket, list(paths)))

    async def delete_presentation(self, presentation_id, user_id):
        self.deleted.append(presentation_id)
        self.presentations.pop(presentation_id)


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


# -- Export ---------------------------------------------------------------------

def test_exports_an_ai_deck_as_a_named_download(api):
    client, store = api
    deck = store.add()
    res = client.get(f"/api/content/presentations/{deck}/export.pptx")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.presentationml")
    assert res.headers["content-disposition"] == 'attachment; filename="sleep-focus-a-talk.pptx"'
    prs = Presentation(BytesIO(res.content))
    assert [s.notes_slide.notes_text_frame.text for s in prs.slides] == ["Script 1", "Script 2"]


def test_exports_an_imported_deck_from_its_original(api):
    client, store = api
    store.files["u/d/original.pptx"] = pptx_bytes()
    deck = store.add(source="import", original_path="u/d/original.pptx")
    res = client.get(f"/api/content/presentations/{deck}/export.pptx")
    prs = Presentation(BytesIO(res.content))
    assert [s.shapes.title.text for s in prs.slides] == ["Imported 1", "Imported 2"]
    assert prs.slides[1].notes_slide.notes_text_frame.text == "Script 2"


def test_a_missing_original_is_409(api):
    client, store = api
    deck = store.add(source="import", original_path="u/d/gone.pptx")
    res = client.get(f"/api/content/presentations/{deck}/export.pptx")
    assert (res.status_code, res.json()["code"]) == (409, "invalid_state")


def test_no_export_while_the_script_is_being_written(api):
    client, store = api
    res = client.get(f"/api/content/presentations/{store.add(status='generating')}/export.pptx")
    assert (res.status_code, res.json()["code"]) == (409, "job_in_progress")


def test_someone_elses_deck_cannot_be_exported(api):
    client, store = api
    res = client.get(f"/api/content/presentations/{store.add(user=OTHER)}/export.pptx")
    assert (res.status_code, res.json()["code"]) == (404, "not_found")


# -- Restore ----------------------------------------------------------------------

def test_restore_returns_the_slide_and_the_undo_revision(api):
    client, _ = api
    res = client.post(f"/api/content/slides/{uuid4()}/revisions/{uuid4()}/restore")
    assert res.status_code == 200
    assert res.json() == {"slide": {"id": res.json()["slide"]["id"], "title": "Restored"}, "revision_id": "rev-new"}


@pytest.mark.parametrize("code,status", [("not_found", 404), ("invalid_state", 409)])
def test_restore_refusals(api, code, status):
    client, store = api
    store.restore_error = JobRefused(code)
    res = client.post(f"/api/content/slides/{uuid4()}/revisions/{uuid4()}/restore")
    assert (res.status_code, res.json()["code"]) == (status, code)


def test_restore_needs_uuids(api):
    client, _ = api
    assert client.post(f"/api/content/slides/x/revisions/{uuid4()}/restore").status_code == 422


# -- Delete -------------------------------------------------------------------------

def test_delete_removes_the_files_then_the_row(api):
    client, store = api
    deck = store.add(source="import", original_path="u/d/original.pptx", images=["u/d/1.png", "u/d/2.png"])
    res = client.delete(f"/api/content/presentations/{deck}")
    assert res.status_code == 204 and res.content == b""
    assert store.removed == [("presentation-uploads", ["u/d/original.pptx"]), ("slide-images", ["u/d/1.png", "u/d/2.png"])]
    assert store.deleted == [deck]


def test_delete_keeps_the_row_if_files_cannot_be_removed(api):
    client, store = api
    deck = store.add(original_path="u/d/original.pptx")
    store.down = True
    res = client.delete(f"/api/content/presentations/{deck}")
    assert (res.status_code, res.json()["code"]) == (503, "service_unavailable")
    assert deck in store.presentations


def test_someone_elses_deck_cannot_be_deleted(api):
    client, store = api
    deck = store.add(user=OTHER)
    assert client.delete(f"/api/content/presentations/{deck}").status_code == 404
    assert store.deleted == []
