"""The LibreOffice converter (spec 6.7, 10.2). Tests marked ``libreoffice`` run the
real program and are skipped when it isn't installed; each conversion takes a
few seconds."""

import asyncio
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.services.content import converter as conv
from app.services.content.converter import (
    ConversionError, LibreOfficeConverter, NullConverter, console_launcher, run_process,
)
from app.services.content.pptx_extractor import check_pptx, extract, sniff
from tests import pptx_factory as f

SOFFICE = conv.find_soffice()
needs_libreoffice = pytest.mark.skipif(SOFFICE is None, reason="LibreOffice is not installed")


@pytest.fixture(scope="module")
def office():
    version = conv.probe(SOFFICE)
    if version is None:
        pytest.skip("LibreOffice did not answer --version")
    return LibreOfficeConverter(SOFFICE, version)


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


@pytest.mark.libreoffice
@needs_libreoffice
def test_detect_finds_libreoffice_and_its_version():
    found = conv.detect()
    assert found.available() and found.version and found.version[0].isdigit()


@pytest.mark.libreoffice
@needs_libreoffice
def test_an_old_ppt_converts_and_passes_the_checks(office, tmp_path):
    src = tmp_path / "deck.pptx"
    src.write_bytes(f.simple_deck(3))
    ppt = asyncio.run(office._convert(src, "ppt", tmp_path / "ppt", 60))   # make a real .ppt
    assert sniff(ppt.read_bytes(), "deck.ppt") == "ole"

    pptx = asyncio.run(office.ppt_to_pptx(ppt, tmp_path / "back"))
    slides = extract(check_pptx(pptx.read_bytes()))
    assert [s["title"] for s in slides] == ["Slide 1", "Slide 2", "Slide 3"]
    assert slides[0]["notes"] == "Say this on slide 1."


@pytest.mark.libreoffice
@needs_libreoffice
def test_fourteen_slides_give_fourteen_images_1600_wide(office, tmp_path):
    src = tmp_path / "deck.pptx"
    src.write_bytes(f.simple_deck(14))
    pngs = asyncio.run(office.render_slides(src, tmp_path / "out"))
    assert len(pngs) == 14
    width, height = png_size(pngs[0])
    assert width == 1600 and 895 <= height <= 905   # 16:9


@pytest.mark.libreoffice
@needs_libreoffice
def test_hidden_slides_have_no_page(office, tmp_path):
    src = tmp_path / "deck.pptx"
    src.write_bytes(f.simple_deck(4, hidden=(3,)))
    assert len(asyncio.run(office.render_slides(src, tmp_path / "out"))) == 3


@pytest.mark.libreoffice
@needs_libreoffice
def test_a_file_libreoffice_cannot_read_is_a_conversion_error(office, tmp_path):
    src = tmp_path / "upload.ppt"
    src.write_bytes(f.legacy_ppt())   # an OLE header and nothing else
    with pytest.raises(ConversionError):
        asyncio.run(office.ppt_to_pptx(src, tmp_path / "out"))


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        import os
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_a_timeout_kills_the_whole_process_tree(tmp_path):
    pid_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    started = time.monotonic()
    with pytest.raises(ConversionError) as exc:
        run_process([sys.executable, "-c", script], timeout_s=3)
    assert "timed out" in exc.value.reason
    assert time.monotonic() - started < 20
    child = int(pid_file.read_text())
    for _ in range(20):
        if not _alive(child):
            break
        time.sleep(0.25)
    assert not _alive(child)


def test_a_failing_program_is_a_conversion_error():
    with pytest.raises(ConversionError):
        run_process([sys.executable, "-c", "import sys; sys.exit(3)"], timeout_s=10)


def test_a_missing_program_is_a_conversion_error(tmp_path):
    with pytest.raises(ConversionError):
        run_process([str(tmp_path / "nothing.exe")], timeout_s=5)


def test_the_null_converter_refuses_politely(tmp_path):
    null = NullConverter()
    assert not null.available() and null.version is None
    with pytest.raises(ConversionError):
        asyncio.run(null.render_slides(tmp_path / "x.pptx", tmp_path))


def test_turned_off_or_missing_means_the_null_converter(tmp_path):
    assert isinstance(conv.detect(enabled=False), NullConverter)
    assert isinstance(conv.detect(str(tmp_path / "soffice.exe")), NullConverter)


def test_windows_uses_the_console_launcher(tmp_path):
    exe, com = tmp_path / "soffice.exe", tmp_path / "soffice.com"
    exe.write_bytes(b"")
    assert console_launcher(str(exe)) == str(exe)
    com.write_bytes(b"")
    assert console_launcher(str(com)) == str(com)
    assert console_launcher(str(exe)) == str(com)


def test_health_reports_the_converter(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import create_app

    with TestClient(create_app()) as client:   # LIBREOFFICE_ENABLED=false in tests
        body = client.get("/api/health").json()
    assert body["libreoffice"] == {"available": False, "version": None}
