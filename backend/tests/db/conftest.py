"""A throwaway Postgres cluster for the migration and quota tests.

The cluster is made with ``initdb`` in a temporary folder, runs on a free port
with trust auth on localhost only, gets a small Supabase stand-in
(``supabase_shim.sql``) and then every file in ``supabase/migrations`` in
order. It is stopped and deleted after the run. It never touches an existing
Postgres service or the live Supabase project.

Postgres is found through ``PG_BIN`` (its ``bin`` folder), then ``PATH``, then
the usual install folders. Without it these tests are skipped.
"""

from __future__ import annotations

import glob
import os
import shutil
import socket
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = ROOT / "supabase" / "migrations"
SHIM = Path(__file__).with_name("supabase_shim.sql")
EXE = ".exe" if os.name == "nt" else ""
INSTALL_GLOBS = (
    r"C:\Program Files\PostgreSQL\*\bin",
    "/usr/lib/postgresql/*/bin",
    "/opt/homebrew/opt/postgresql@*/bin",
    "/usr/local/opt/postgresql@*/bin",
)


def _version(path: Path) -> int:
    digits = "".join(ch for ch in path.parent.name if ch.isdigit())
    return int(digits) if digits else 0


def find_pg_bin() -> Path | None:
    candidates: list[Path] = []
    if os.environ.get("PG_BIN"):
        candidates.append(Path(os.environ["PG_BIN"]))
    on_path = shutil.which("initdb")
    if on_path:
        candidates.append(Path(on_path).parent)
    for pattern in INSTALL_GLOBS:
        candidates.extend(sorted((Path(p) for p in glob.glob(pattern)), key=_version, reverse=True))
    for folder in candidates:
        if (folder / f"initdb{EXE}").exists() and (folder / f"pg_ctl{EXE}").exists():
            return folder
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def pg_dsn():
    bin_dir = find_pg_bin()
    if bin_dir is None:
        pytest.skip("PostgreSQL not found: set PG_BIN to its bin folder to run the database tests")

    tmp = Path(tempfile.mkdtemp(prefix="intellispeak-pg-"))
    data = tmp / "data"
    pg_ctl = str(bin_dir / f"pg_ctl{EXE}")
    subprocess.run(
        [str(bin_dir / f"initdb{EXE}"), "-D", str(data), "-U", "postgres", "-A", "trust",
         "-E", "UTF8", "--no-locale"],
        check=True, capture_output=True,
    )
    port = _free_port()
    # The server inherits pg_ctl's handles, so its output goes to a log file
    # rather than a pipe that would never close.
    subprocess.run(
        [pg_ctl, "-D", str(data), "-l", str(tmp / "server.log"), "-w", "-t", "60",
         "-o", f"-p {port} -c listen_addresses=localhost -c fsync=off", "start"],
        check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        dsn = f"host=localhost port={port} user=postgres dbname=postgres"
        with psycopg.connect(dsn, autocommit=True) as conn:
            for path in [SHIM, *sorted(MIGRATIONS.glob("*.sql"))]:
                try:
                    conn.execute(path.read_text(encoding="utf-8"))
                except psycopg.Error as exc:
                    pytest.fail(f"{path.name} failed to apply: {exc}")
        yield dsn
    finally:
        subprocess.run(
            [pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        shutil.rmtree(tmp, ignore_errors=True)


class Db:
    """Small helpers over one autocommit connection (superuser unless switched)."""

    def __init__(self, conn):
        self.conn = conn

    def one(self, sql, params=None):
        row = self.conn.execute(sql, params).fetchone()
        if row is None:
            return None
        return row[0] if len(row) == 1 else row

    def all(self, sql, params=None):
        return self.conn.execute(sql, params).fetchall()

    def new_user(self) -> str:
        # The Module 1 trigger creates the profile.
        return str(self.one("insert into auth.users (email) values (null) returning id"))

    def new_presentation(self, user: str, **cols) -> str:
        values = {
            "user_id": user, "title": "Sleep and attention", "topic": "Sleep and attention",
            "audience": "Students", "duration_min": 8, "goal": "inform", "tone": "conversational",
            "source": "ai", **cols,
        }
        names = ", ".join(values)
        marks = ", ".join(["%s"] * len(values))
        return str(self.one(f"insert into public.presentations ({names}) values ({marks}) returning id",
                            list(values.values())))

    def new_slide(self, user: str, presentation: str, position: int, **cols) -> str:
        values = {"presentation_id": presentation, "user_id": user, "position": position, **cols}
        names = ", ".join(values)
        marks = ", ".join(["%s"] * len(values))
        return str(self.one(f"insert into public.presentation_slides ({names}) values ({marks}) returning id",
                            list(values.values())))

    @contextmanager
    def as_role(self, role: str, user: str | None = None):
        """Runs the block in one transaction as an API role, like a PostgREST request."""
        with self.conn.transaction():
            self.conn.execute("select set_config('request.jwt.claim.sub', %s, true)", (user or "",))
            self.conn.execute(f"set local role {role}")
            yield self

    def as_user(self, user: str):
        return self.as_role("authenticated", user)


@pytest.fixture
def db(pg_dsn):
    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        yield Db(conn)
