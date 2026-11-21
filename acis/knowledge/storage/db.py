"""SQLite connection + schema for the decision audit log.

Zero-config: the database file is created on first use at the path given by
``AGRI_AI_DB_PATH`` (default ``data/agri.db``).  SQLite is part of the Python
standard library so no extra dependency is required.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from acis.config import db_path as _configured_db_path

#: Explicit path override (tests / offline evaluation pin a throw-away file).
#: ``None`` means "resolve ``AGRI_AI_DB_PATH`` on every connection", so
#: ``load_env()`` or runtime environment changes are picked up instead of
#: being frozen at import time.
_DB_PATH: Path | None = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at         TEXT    NOT NULL,
    greenhouse_id      TEXT,
    crop               TEXT,
    intent             TEXT,
    query              TEXT    NOT NULL,
    decision           TEXT,
    confidence         REAL,
    risk_level         TEXT,
    judge_mode         TEXT,
    need_human_review  INTEGER DEFAULT 0,
    action_plan        TEXT,
    traces             TEXT,
    debate             TEXT,
    judge_analysis     TEXT,
    feedback           TEXT,
    feedback_note      TEXT,
    feedback_at        TEXT,
    outcome            TEXT,
    trace_id           TEXT,
    trace_json         TEXT,
    report_json        TEXT
);
CREATE INDEX IF NOT EXISTS idx_decisions_created ON decisions(created_at DESC);
"""

def _ensure_columns(conn: sqlite3.Connection) -> None:
    """Add feedback columns to pre-existing databases (idempotent)."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(decisions)").fetchall()}
    for col, decl in [
        ("feedback", "TEXT"),
        ("feedback_note", "TEXT"),
        ("feedback_at", "TEXT"),
        ("outcome", "TEXT"),
        ("trace_id", "TEXT"),
        ("trace_json", "TEXT"),
        ("report_json", "TEXT"),
    ]:
        if col not in cols:
            conn.execute(f"ALTER TABLE decisions ADD COLUMN {col} {decl}")


def db_path() -> Path:
    """Return the database path, resolving ``AGRI_AI_DB_PATH`` at call time.

    A non-``None`` ``_DB_PATH`` (set by tests or the offline evaluation) wins
    over the environment so throw-away databases stay isolated.
    """
    if _DB_PATH is not None:
        return _DB_PATH
    return _configured_db_path()


def get_connection() -> sqlite3.Connection:
    """Return a connection with the schema initialised (idempotent)."""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(_SCHEMA)
    _ensure_columns(conn)
    conn.commit()
    return conn

@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    """Yield an initialised connection and close it afterwards."""
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()

