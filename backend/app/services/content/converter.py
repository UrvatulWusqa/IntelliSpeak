"""LibreOffice conversion for imports (spec 6.7, FR2.5.7).

One interface, ``SlideConverter``: ``available()``, ``ppt_to_pptx`` and
``render_slides``. ``LibreOfficeConverter`` runs LibreOffice; ``NullConverter``
stands in when it isn't installed, so the rest of the app never checks for it.

LibreOffice handles untrusted files, so every run (spec 9):

* starts from an argument list, never a shell, with no macro flags;
* gets a fresh temporary profile, deleted afterwards, so an open LibreOffice
  window or another run can't block it;
* is killed with its whole process tree on timeout;
* waits its turn: one LibreOffice process at a time.

On Windows the console launcher ``soffice.com`` is used. ``soffice.exe`` is the
GUI launcher and can wait forever even for ``--version``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_S = 15
PPT_TIMEOUT_S = 60
PDF_TIMEOUT_S = 120
IMAGE_WIDTH = 1600

DEFAULT_PATHS = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "/usr/bin/soffice",
    "/usr/local/bin/soffice",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
)


class ConversionError(Exception):
    """LibreOffice failed, timed out or wrote nothing. ``reason`` is for logs only."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class SlideConverter(Protocol):
    version: str | None

    def available(self) -> bool: ...

    async def ppt_to_pptx(self, path: Path, out_dir: Path) -> Path: ...

    async def render_slides(self, pptx_path: Path, out_dir: Path) -> list[Path]: ...


class NullConverter:
    """No LibreOffice: .ppt is refused and imported slides stay text only."""

    version = None

    def __init__(self, reason: str = "not installed"):
        self.reason = reason

    def available(self) -> bool:
        return False

    async def ppt_to_pptx(self, path: Path, out_dir: Path) -> Path:
        raise ConversionError("LibreOffice is not available")

    async def render_slides(self, pptx_path: Path, out_dir: Path) -> list[Path]:
        raise ConversionError("LibreOffice is not available")


# -- Processes ------------------------------------------------------------------

def kill_tree(proc: subprocess.Popen) -> None:
    """Kills the process and everything it started (soffice starts soffice.bin)."""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Could not kill LibreOffice process tree %s: %s", proc.pid, exc)
    try:
        proc.kill()
        proc.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def run_process(args: list[str], timeout_s: float, *, capture: bool = False) -> str:
    """Runs one process to the end, killing its tree after ``timeout_s``. Returns stdout when ``capture``."""
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "stdout": subprocess.PIPE if capture else subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True  # its own process group, for killpg
    try:
        proc = subprocess.Popen(args, **kwargs)  # noqa: S603 - argument list, no shell
    except OSError as exc:
        raise ConversionError(f"could not start LibreOffice: {exc}") from exc
    try:
        out, _ = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        raise ConversionError(f"timed out after {timeout_s:g} s") from None
    if proc.returncode != 0:
        raise ConversionError(f"exited with {proc.returncode}")
    return (out or b"").decode("utf-8", "replace") if capture else ""


def console_launcher(path: str) -> str:
    """``soffice.com`` next to ``soffice.exe`` on Windows; the path itself elsewhere."""
    p = Path(path)
    if p.suffix.lower() == ".exe" and p.with_suffix(".com").is_file():
        return str(p.with_suffix(".com"))
    return path


def find_soffice(configured: str = "") -> str | None:
    if configured:
        return configured if Path(configured).is_file() else None
    for path in DEFAULT_PATHS:
        if Path(path).is_file():
            return path
    return shutil.which("soffice")


_VERSION = re.compile(r"LibreOffice\s+([\d.]+)")


def probe(path: str, timeout_s: float = PROBE_TIMEOUT_S) -> str | None:
    """``soffice --version``: the version number, or None if it doesn't answer properly."""
    try:
        out = run_process([console_launcher(path), "--version"], timeout_s, capture=True)
    except ConversionError as exc:
        logger.warning("LibreOffice at %s did not answer --version: %s", path, exc.reason)
        return None
    match = _VERSION.search(out)
    return match.group(1) if match else None


# -- LibreOffice --------------------------------------------------------------------

def _remove_dir(path: Path) -> None:
    # soffice.bin can hold its profile for a moment after exiting on Windows.
    for _ in range(3):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(0.5)


@dataclass
class LibreOfficeConverter:
    soffice: str
    version: str | None = None

    def __post_init__(self) -> None:
        self.soffice = console_launcher(self.soffice)
        self._turn = asyncio.Semaphore(1)

    def available(self) -> bool:
        return True

    def _convert_sync(self, src: Path, fmt: str, out_dir: Path, timeout_s: float) -> Path:
        profile = Path(tempfile.mkdtemp(prefix="intellispeak-lo-"))
        try:
            run_process([
                self.soffice, "--headless", "--norestore", "--nolockcheck", "--nologo", "--nodefault",
                f"-env:UserInstallation={profile.as_uri()}",
                "--convert-to", fmt, "--outdir", str(out_dir), str(src),
            ], timeout_s)
        finally:
            _remove_dir(profile)
        result = out_dir / f"{src.stem}.{fmt}"
        if not result.is_file() or result.stat().st_size == 0:
            raise ConversionError(f"LibreOffice wrote no .{fmt} file")
        return result

    async def _convert(self, src: Path, fmt: str, out_dir: Path, timeout_s: float) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        async with self._turn:
            return await asyncio.to_thread(self._convert_sync, src, fmt, out_dir, timeout_s)

    async def ppt_to_pptx(self, path: Path, out_dir: Path) -> Path:
        return await self._convert(path, "pptx", out_dir, PPT_TIMEOUT_S)

    async def render_slides(self, pptx_path: Path, out_dir: Path) -> list[Path]:
        """One PNG per page of LibreOffice's PDF, 1,600 px wide. Hidden slides have no page."""
        pdf = await self._convert(pptx_path, "pdf", out_dir / "pdf", PDF_TIMEOUT_S)
        return await asyncio.to_thread(pdf_to_pngs, pdf, out_dir)


def pdf_to_pngs(pdf: Path, out_dir: Path, width: int = IMAGE_WIDTH) -> list[Path]:
    import pymupdf

    paths = []
    try:
        doc = pymupdf.open(pdf)
    except Exception as exc:  # noqa: BLE001 - any PyMuPDF failure is a failed render
        raise ConversionError(f"could not open the PDF: {exc}") from exc
    with doc:
        for number, page in enumerate(doc, start=1):
            zoom = width / page.rect.width
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            path = out_dir / f"page-{number}.png"
            pix.save(str(path))
            paths.append(path)
    return paths


# -- The app's converter ----------------------------------------------------------------

_converter: SlideConverter | None = None


def detect(soffice_path: str = "", enabled: bool = True) -> SlideConverter:
    """Finds LibreOffice and checks that it answers (blocking: run it in a thread)."""
    if not enabled:
        return NullConverter("turned off (LIBREOFFICE_ENABLED=false)")
    path = find_soffice(soffice_path)
    if path is None:
        where = f"at SOFFICE_PATH={soffice_path}" if soffice_path else "in the usual places"
        logger.info("LibreOffice not found %s: .ppt files are refused and imported slides stay text only", where)
        return NullConverter("not installed")
    version = probe(path)
    if version is None:
        return NullConverter(f"{path} did not answer")
    logger.info("LibreOffice %s found at %s", version, path)
    return LibreOfficeConverter(path, version)


async def init_converter(soffice_path: str = "", enabled: bool = True) -> SlideConverter:
    """Runs once at startup; the answer is cached for the life of the app."""
    global _converter
    _converter = await asyncio.to_thread(detect, soffice_path, enabled)
    return _converter


def get_converter() -> SlideConverter:
    """FastAPI dependency. Before startup has probed, LibreOffice counts as missing."""
    return _converter or NullConverter("not checked yet")


def status() -> dict[str, object]:
    """For GET /api/health."""
    converter = get_converter()
    return {"available": converter.available(), "version": converter.version}
