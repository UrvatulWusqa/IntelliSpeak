"""The import routes and service (spec 5.1, 6.7): analyze, commit, replace,
slide images, retry and the 24-hour clean-up, with an in-memory store."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api import content_routes
from app.core import config
from app.core.auth import AuthenticatedUser, get_current_user
from app.services.content import importer
from app.services.content.converter import ConversionError, NullConverter, get_converter
from app.services.llm.fake_gateway import FakeGateway
from app.services.llm.gemini_gateway import get_llm_gateway
from app.services.supabase_gateway import FileMissing, JobRefused, QuotaExceeded, SupabaseUnavailable
from tests import pptx_factory as f

USER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
UPLOADS, IMAGES = "presentation-uploads", "slide-images"


class Store:
    """In-memory Storage plus the import, presentation and render calls."""

    def __init__(self):
        self.files = {}
        self.imports = {}
        self.presentations = {}
        self.slides = {}
        self.quota = None
        self.down = False
        self.commits = []

    def put(self, path, data, bucket=UPLOADS):
        self.files[(bucket, path)] = data
        return path

    async def download_file(self, bucket, path):
        if self.down:
            raise SupabaseUnavailable("down")
        if (bucket, path) not in self.files:
            raise FileMissing(path)
        return self.files[(bucket, path)]

    async def upload_file(self, bucket, path, data, content_type):
        self.files[(bucket, path)] = data

    async def copy_file(self, bucket, source, destination):
        if (bucket, source) not in self.files:
            raise FileMissing(source)
        self.files[(bucket, destination)] = self.files[(bucket, source)]

    async def remove_files(self, bucket, paths):
        for path in paths:
            self.files.pop((bucket, path), None)

    async def insert_import(self, row):
        if self.down:
            raise SupabaseUnavailable("down")
        row = {"id": str(uuid4()), "created_at": datetime.now(timezone.utc), "presentation_id": None, **row}
        self.imports[row["id"]] = row
        return row

    async def get_import(self, import_id, user_id):
        row = self.imports.get(import_id)
        return row if row and row["user_id"] == user_id else None

    async def abandon_imports(self, ids):
        for i in ids:
            if self.imports[i]["status"] in ("analyzed", "rejected"):
                self.imports[i]["status"] = "abandoned"

    async def stale_imports(self, before, limit=200):
        return [{"id": r["id"], "storage_path": r["storage_path"]} for r in self.imports.values()
                if r["status"] in ("analyzed", "rejected") and r["created_at"] < before]

    async def commit_import(self, import_id, user_id, *, presentation_id, title, mode, duration_min,
                            original_path, render_status, slides, **quota_args):
        self.commits.append({"mode": mode, "slides": slides, **quota_args})
        row = await self.get_import(import_id, user_id)
        if row is None:
            raise JobRefused("not_found")
        if row["status"] != "analyzed":
            raise JobRefused("invalid_state")
        if mode == "ai" and self.quota:
            raise QuotaExceeded(self.quota)
        has_notes = any(s["notes"].strip() for s in slides)
        self.presentations[presentation_id] = {
            "id": presentation_id, "user_id": user_id, "title": title, "source": "import",
            "duration_min": duration_min, "original_path": original_path, "render_status": render_status,
            "status": "generating" if mode == "ai" else ("ready" if mode == "notes" and has_notes else "needs_script"),
        }
        self.slides[presentation_id] = [
            {**s, "image_path": None, "script": s["notes"] if mode == "notes" else ""} for s in slides
        ]
        row.update(status="committed", presentation_id=presentation_id)
        return 7 if mode == "ai" else None

    async def get_presentation(self, presentation_id, user_id):
        row = self.presentations.get(presentation_id)
        return row if row and row["user_id"] == user_id else None

    async def set_render_status(self, presentation_id, status, *, current):
        row = self.presentations.get(presentation_id)
        if not row or row["render_status"] not in current:
            return False
        row["render_status"] = status
        return True

    async def save_slide_images(self, presentation_id, user_id, images):
        row = await self.get_presentation(presentation_id, user_id)
        if not row or row["render_status"] != "rendering":
            return False
        by_position = {i["position"]: i["path"] for i in images}
        for slide in self.slides[presentation_id]:
            slide["image_path"] = by_position.get(slide["position"])
        row["render_status"] = "done"
        return True

    async def fail_unfinished_renders(self):
        n = 0
        for row in self.presentations.values():
            if row["render_status"] in ("pending", "rendering"):
                row["render_status"] = "failed"
                n += 1
        return n


class FakeConverter:
    """Stands in for LibreOffice: converts .ppt to a given deck and draws one PNG per visible slide."""

    version = "26.8"

    def __init__(self, pptx=None, fail=None, pages=None):
        self.pptx = pptx or f.simple_deck(2)
        self.fail = fail
        self.pages = pages
        self.renders = 0

    def available(self):
        return True

    async def ppt_to_pptx(self, path, out_dir):
        if self.fail == "ppt":
            raise ConversionError("timed out after 60 s")
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "upload.pptx"
        out.write_bytes(self.pptx)
        return out

    async def render_slides(self, pptx_path, out_dir):
        self.renders += 1
        if self.fail == "render":
            raise ConversionError("timed out after 120 s")
        from app.services.content.pptx_extractor import check_pptx, hidden_flags
        visible = hidden_flags(check_pptx(pptx_path.read_bytes())).count(False)
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for i in range(self.pages if self.pages is not None else visible):
            p = out_dir / f"page-{i + 1}.png"
            p.write_bytes(b"\x89PNG fake page " + str(i + 1).encode())
            paths.append(p)
        return paths


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    config.get_settings.cache_clear()
    from app.main import create_app

    store = Store()
    converter = {"value": FakeConverter()}
    jobs = []

    async def fake_job(store_, gateway, settings, *, user_id, presentation_id, usage_id):
        jobs.append({"presentation_id": presentation_id, "usage_id": usage_id})

    monkeypatch.setattr(importer.script_job, "run_script_job", fake_job)
    app = create_app()
    user = AuthenticatedUser(id=USER, email="student@example.com", role="authenticated", claims={})
    app.dependency_overrides[content_routes.get_content_store] = lambda: store
    app.dependency_overrides[get_converter] = lambda: converter["value"]
    app.dependency_overrides[get_llm_gateway] = lambda: FakeGateway()
    app.dependency_overrides[get_current_user] = lambda: user
    monkeypatch.setattr("app.core.auth.verify_supabase_token", lambda token, settings=None: user)
    client = TestClient(app, headers={"Authorization": "Bearer test-token"})
    yield client, store, converter, jobs
    config.get_settings.cache_clear()


def analyze(client, path, name="deck.pptx"):
    return client.post("/api/content/imports/analyze", json={"storage_path": path, "original_name": name})


def upload(store, data, ext="pptx", user=USER):
    return store.put(f"{user}/{uuid4()}.{ext}", data)


def analyzed(client, store, data=None, **kw):
    path = upload(store, data or f.rich_deck())
    res = analyze(client, path, **kw)
    assert res.status_code == 200, res.text
    return res.json()["import_id"], path


def commit(client, import_id, **body):
    return client.post(f"/api/content/imports/{import_id}/commit", json={"title": "My deck", **body})


# -- Analyze ----------------------------------------------------------------------

def test_a_valid_deck_is_analyzed_with_counts_and_a_preview(api):
    client, store, _, _ = api
    path = upload(store, f.rich_deck())
    res = analyze(client, path)
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["slide_count"], body["notes_count"], body["converted"]) == (4, 1, False)
    assert [p["title"] for p in body["preview"]] == ["Why sleep matters", "Survey results", "What we can change"]
    row = store.imports[body["import_id"]]
    assert (row["status"], row["storage_path"], row["slide_count"]) == ("analyzed", path, 4)
    assert row["extracted"][1]["body"].startswith("Hours slept a night\nGroup | Hours")
    assert (UPLOADS, path) in store.files   # kept until commit or Replace


def test_the_preview_shows_the_grouped_blocks(api):
    client, store, _, _ = api
    body = analyze(client, upload(store, f.layout_deck())).json()
    first = body["preview"][0]
    assert first["title"] == "One support journey — with safety and consent throughout"
    assert first["kicker"] == "03 · PROPOSED SOLUTION & EFFECTIVENESS"
    assert first["blocks"][:2] == ["01 Listen: English voice + optional camera",
                                   "02 Understand: Text, vocal and facial cues"]
    assert first["more_blocks"] == 0
    row = store.imports[body["import_id"]]
    assert row["extracted"][0]["blocks"][5] == f.BENEFIT and row["extracted"][4]["visual"] is True


@pytest.mark.parametrize("make, name, status, code", [
    (lambda: b"plain text", "notes.pptx", 415, "file_type_invalid"),
    (f.encrypted_pptx, "secret.pptx", 422, "file_encrypted"),
    (f.zip_bomb, "bomb.pptx", 422, "file_corrupt"),
    (f.without_presentation_xml, "broken.pptx", 422, "file_corrupt"),
    (f.textless_deck, "blank.pptx", 422, "no_text_found"),
], ids=["renamed .txt", "encrypted", "zip bomb", "no presentation.xml", "no text"])
def test_rejections_record_the_code_and_delete_the_file(api, make, name, status, code):
    client, store, _, _ = api
    path = upload(store, make())
    res = analyze(client, path, name)
    assert (res.status_code, res.json()["code"]) == (status, code)
    [row] = store.imports.values()
    assert (row["status"], row["error_code"]) == ("rejected", code)
    assert (UPLOADS, path) not in store.files


def test_sixty_one_slides_says_how_many(api):
    client, store, _, _ = api
    res = analyze(client, upload(store, f.deck_with_slides(61)))
    assert (res.status_code, res.json()["code"], res.json()["slide_count"]) == (422, "too_many_slides", 61)


def test_over_25_mb_is_413(api, monkeypatch):
    client, store, _, _ = api
    monkeypatch.setattr(importer, "MAX_BYTES", 1000)
    res = analyze(client, upload(store, f.simple_deck(1)))
    assert (res.status_code, res.json()["code"]) == (413, "file_too_large")


@pytest.mark.parametrize("path", [
    f"{OTHER}/x.pptx", f"{USER}/../{OTHER}/x.pptx", f"{USER}/sub/x.pptx", f"{USER}/x.txt", f"{USER}\\x.pptx",
    f"{USER}/{uuid4()}/original.pptx",
], ids=["other user", "dot dot", "subfolder", "wrong extension", "backslash", "a committed original"])
def test_paths_outside_the_users_upload_folder_are_refused_and_never_touched(api, path):
    client, store, _, _ = api
    store.put(path, f.simple_deck(1))
    res = analyze(client, path)
    assert (res.status_code, res.json()["code"]) == (404, "not_found")
    assert (UPLOADS, path) in store.files and store.imports == {}


def test_a_missing_upload_is_404(api):
    client, _, _, _ = api
    res = analyze(client, f"{USER}/{uuid4()}.pptx")
    assert (res.status_code, res.json()["code"]) == (404, "not_found")


def test_an_old_ppt_without_libreoffice_is_legacy_ppt(api):
    client, store, converter, _ = api
    converter["value"] = NullConverter()
    path = upload(store, f.legacy_ppt(), "ppt")
    res = analyze(client, path, "old.ppt")
    assert (res.status_code, res.json()["code"]) == (415, "legacy_ppt")
    assert (UPLOADS, path) not in store.files


def test_an_old_ppt_is_converted_and_the_pptx_kept(api):
    client, store, _, _ = api
    path = upload(store, f.legacy_ppt(), "ppt")
    res = analyze(client, path, "old.ppt")
    assert res.status_code == 200, res.text
    assert (res.json()["converted"], res.json()["slide_count"]) == (True, 2)
    row = store.imports[res.json()["import_id"]]
    assert row["storage_path"] == path[:-4] + ".pptx"
    assert (UPLOADS, path) not in store.files and (UPLOADS, row["storage_path"]) in store.files


def test_a_failed_conversion_is_conversion_failed(api):
    client, store, converter, _ = api
    converter["value"] = FakeConverter(fail="ppt")
    res = analyze(client, upload(store, f.legacy_ppt(), "ppt"), "old.ppt")
    assert (res.status_code, res.json()["code"]) == (422, "conversion_failed")


def test_a_converted_file_still_goes_through_the_checks(api):
    client, store, converter, _ = api
    converter["value"] = FakeConverter(pptx=f.deck_with_slides(61))
    res = analyze(client, upload(store, f.legacy_ppt(), "ppt"), "old.ppt")
    assert (res.status_code, res.json()["code"]) == (422, "too_many_slides")


def test_the_database_down_is_503(api):
    client, store, _, _ = api
    path = upload(store, f.simple_deck(1))
    store.down = True
    assert analyze(client, path).json()["code"] == "service_unavailable"


# -- Commit ------------------------------------------------------------------------

def test_commit_with_notes_makes_a_ready_deck_and_moves_the_file(api):
    client, store, _, jobs = api
    import_id, path = analyzed(client, store)
    res = commit(client, import_id, script_mode="notes")
    assert res.status_code == 201, res.text
    body = res.json()
    deck = store.presentations[body["presentation_id"]]
    assert (body["status"], deck["status"]) == ("ready", "ready")
    assert deck["original_path"] == f"{USER}/{body['presentation_id']}/original.pptx"
    assert (UPLOADS, deck["original_path"]) in store.files and (UPLOADS, path) not in store.files
    slides = store.slides[body["presentation_id"]]
    assert slides[0]["script"] == "Open with the question.\nThen the numbers."
    assert slides[1]["bullets"] == ["Hours slept a night", "Group | Hours", "Year 9 | 7.1", "Year 12 |",
                                    "Source: class survey"]
    assert slides[3]["bullets"] == [] and jobs == []


def test_the_import_keeps_every_block_but_bullets_take_the_first_five(api):
    client, store, _, _ = api
    import_id, _ = analyzed(client, store, f.layout_deck())
    commit(client, import_id, script_mode="none")
    cards = store.commits[0]["slides"][0]
    assert cards["bullets"] == ["01 Listen: English voice + optional camera",
                                "02 Understand: Text, vocal and facial cues", "03 Context: Weighted fusion + Dual-RAG",
                                "04 Respond: Guarded English reply + avatar", "05 Continue: Insights, wellness, therapist"]
    assert len(store.imports[import_id]["extracted"][0]["blocks"]) == 6   # the benefit line stays for the AI


def test_bullets_are_the_first_five_lines_cut_to_160(api):
    client, store, _, _ = api
    prs = f.new_deck()
    f.add_text_slide(prs, "Long", [f"Line {i} " + "word " * 50 for i in range(8)])
    import io
    out = io.BytesIO()
    prs.save(out)
    import_id, _ = analyzed(client, store, out.getvalue())
    commit(client, import_id, script_mode="none")
    [slide] = store.commits[0]["slides"]
    assert len(slide["bullets"]) == 5 and all(len(b) <= 160 for b in slide["bullets"])
    assert slide["bullets"][0].startswith("Line 0") and slide["bullets"][0].endswith("…")


@pytest.mark.parametrize("mode, status", [("none", "needs_script"), ("notes", "needs_script")])
def test_no_script_or_no_notes_needs_a_script(api, mode, status):
    client, store, _, _ = api
    import_id, _ = analyzed(client, store, f.simple_deck(3, notes_every=0))
    assert commit(client, import_id, script_mode=mode).json()["status"] == status


def test_commit_with_ai_starts_the_job_with_the_length(api):
    client, store, _, jobs = api
    import_id, _ = analyzed(client, store)
    res = commit(client, import_id, script_mode="ai", duration_min=6)
    assert res.status_code == 201, res.text
    pid = res.json()["presentation_id"]
    assert res.json()["status"] == "generating"
    assert store.presentations[pid]["duration_min"] == 6
    assert jobs == [{"presentation_id": pid, "usage_id": 7}]


def test_ai_needs_a_length(api):
    client, store, _, _ = api
    import_id, _ = analyzed(client, store)
    res = commit(client, import_id, script_mode="ai")
    assert (res.status_code, res.json()["code"]) == (422, "validation_error")


def test_out_of_generations_leaves_the_import_to_try_another_mode(api):
    client, store, _, jobs = api
    import_id, path = analyzed(client, store)
    store.quota = "user"
    res = commit(client, import_id, script_mode="ai", duration_min=6)
    assert (res.status_code, res.json()["code"]) == (429, "ai_quota_exceeded")
    assert store.presentations == {} and jobs == []
    assert [k for k in store.files] == [(UPLOADS, path)]   # the copy was removed
    store.quota = None
    assert commit(client, import_id, script_mode="notes").status_code == 201


def test_commit_twice_is_409(api):
    client, store, _, _ = api
    import_id, _ = analyzed(client, store)
    assert commit(client, import_id, script_mode="none").status_code == 201
    res = commit(client, import_id, script_mode="none")
    assert (res.status_code, res.json()["code"]) == (409, "invalid_state")


def test_someone_elses_import_is_404(api):
    client, store, _, _ = api
    row = asyncio.run(store.insert_import({"user_id": OTHER, "storage_path": f"{OTHER}/a.pptx",
                                           "status": "analyzed", "extracted": [{"position": 1}]}))
    assert commit(client, row["id"], script_mode="none").status_code == 404
    assert client.delete(f"/api/content/imports/{row['id']}").status_code == 404


def test_a_lost_upload_is_409(api):
    client, store, _, _ = api
    import_id, path = analyzed(client, store)
    store.files.pop((UPLOADS, path))
    res = commit(client, import_id, script_mode="none")
    assert (res.status_code, res.json()["code"]) == (409, "invalid_state")


# -- Slide images (FR2.5.7) ---------------------------------------------------------

def test_commit_renders_one_image_per_slide(api):
    client, store, converter, _ = api
    import_id, _ = analyzed(client, store)
    pid = commit(client, import_id, script_mode="none").json()["presentation_id"]
    assert store.presentations[pid]["render_status"] == "done"
    paths = [s["image_path"] for s in store.slides[pid]]
    assert paths == [f"{USER}/{pid}/{i}.png" for i in range(1, 5)]
    assert all((IMAGES, p) in store.files for p in paths)


def test_hidden_slides_get_no_image_and_pages_map_to_the_visible_ones(api):
    client, store, _, _ = api
    import_id, _ = analyzed(client, store, f.simple_deck(4, hidden=(2,)))
    pid = commit(client, import_id, script_mode="none").json()["presentation_id"]
    paths = [s["image_path"] for s in store.slides[pid]]
    assert paths == [f"{USER}/{pid}/1.png", None, f"{USER}/{pid}/3.png", f"{USER}/{pid}/4.png"]
    assert store.files[(IMAGES, f"{USER}/{pid}/3.png")].endswith(b"page 2")


def test_a_page_count_mismatch_fails_and_leaves_no_images(api):
    client, store, converter, _ = api
    converter["value"] = FakeConverter(pages=2)
    import_id, _ = analyzed(client, store)
    pid = commit(client, import_id, script_mode="none").json()["presentation_id"]
    assert store.presentations[pid]["render_status"] == "failed"
    assert not [k for k in store.files if k[0] == IMAGES]


def test_without_libreoffice_images_are_unavailable(api):
    client, store, converter, _ = api
    converter["value"] = NullConverter()
    import_id, _ = analyzed(client, store)
    body = commit(client, import_id, script_mode="none").json()
    assert body["render_status"] == "unavailable"
    assert store.presentations[body["presentation_id"]]["render_status"] == "unavailable"


def test_a_failed_render_can_be_retried(api):
    client, store, converter, _ = api
    converter["value"] = FakeConverter(fail="render")
    import_id, _ = analyzed(client, store)
    pid = commit(client, import_id, script_mode="none").json()["presentation_id"]
    assert store.presentations[pid]["render_status"] == "failed"

    converter["value"] = FakeConverter()
    res = client.post(f"/api/content/presentations/{pid}/images/retry")
    assert (res.status_code, res.json()) == (202, {"render_status": "pending"})
    assert store.presentations[pid]["render_status"] == "done"

    again = client.post(f"/api/content/presentations/{pid}/images/retry")
    assert (again.status_code, again.json()["code"]) == (409, "invalid_state")


def test_a_deck_deleted_while_rendering_leaves_no_images(api):
    client, store, converter, _ = api
    import_id, _ = analyzed(client, store)

    class Deleting(FakeConverter):
        async def render_slides(self, pptx_path, out_dir):
            pages = await super().render_slides(pptx_path, out_dir)
            store.presentations.clear()
            return pages

    converter["value"] = Deleting()
    commit(client, import_id, script_mode="none")
    assert not [k for k in store.files if k[0] == IMAGES]


def test_startup_fails_unfinished_renders(api):
    _, store, _, _ = api
    store.presentations["p"] = {"id": "p", "user_id": USER, "render_status": "rendering"}

    async def once():
        task = asyncio.create_task(importer.housekeeping_forever(store, every_s=3600))
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(once())
    assert store.presentations["p"]["render_status"] == "failed"


# -- Replace and clean-up -------------------------------------------------------------

def test_replace_deletes_the_upload(api):
    client, store, _, _ = api
    import_id, path = analyzed(client, store)
    res = client.delete(f"/api/content/imports/{import_id}")
    assert res.status_code == 204
    assert store.imports[import_id]["status"] == "abandoned" and (UPLOADS, path) not in store.files
    assert client.delete(f"/api/content/imports/{import_id}").status_code == 204   # already gone is fine


def test_a_committed_import_cannot_be_replaced(api):
    client, store, _, _ = api
    import_id, _ = analyzed(client, store)
    commit(client, import_id, script_mode="none")
    res = client.delete(f"/api/content/imports/{import_id}")
    assert (res.status_code, res.json()["code"]) == (409, "invalid_state")


def test_the_cleanup_removes_uploads_older_than_a_day(api):
    client, store, _, _ = api
    old_id, old_path = analyzed(client, store)
    new_id, new_path = analyzed(client, store)
    done_id, _ = analyzed(client, store)
    commit(client, done_id, script_mode="none")
    for i in (old_id, done_id):
        store.imports[i]["created_at"] -= timedelta(hours=25)

    assert asyncio.run(importer.clean_up_imports(store)) == 1
    assert store.imports[old_id]["status"] == "abandoned" and (UPLOADS, old_path) not in store.files
    assert store.imports[new_id]["status"] == "analyzed" and (UPLOADS, new_path) in store.files
    assert store.imports[done_id]["status"] == "committed"


def test_upload_path_rules():
    assert importer.upload_path_ok(f"{USER}/abc.pptx", USER)
    assert importer.upload_path_ok(f"{USER}/abc.PPT", USER)
    assert not importer.upload_path_ok(f"{USER}/..", USER)
    assert not importer.upload_path_ok(f"{USER}/", USER)
