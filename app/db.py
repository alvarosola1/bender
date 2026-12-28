"""Acceso SQLite: esquema exacto de docs/CONTRACTS.md + tabla de ajustes."""
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    provider TEXT NOT NULL CHECK (provider IN ('meet', 'teams')),
    url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'done', 'error')),
    started_at TEXT,
    ended_at TEXT,
    bot_display_name TEXT NOT NULL DEFAULT 'Bender',
    audio_path TEXT,
    transcript_path TEXT,
    transcript_text TEXT,
    summary TEXT,
    language TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_meetings_created_at ON meetings (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_meetings_status ON meetings (status);
CREATE TABLE IF NOT EXISTS pipeline_jobs (
    meeting_id INTEGER PRIMARY KEY REFERENCES meetings(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'recorded'
        CHECK (status IN ('recorded', 'transcribing', 'summarizing', 'done', 'error')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now_iso(tz_name: str = "Europe/Madrid") -> str:
    try:
        return datetime.now(ZoneInfo(tz_name)).isoformat()
    except Exception:
        return datetime.now().isoformat()


def db_path(data_dir: Path) -> Path:
    return Path(data_dir) / "bender.db"


def init_db(data_dir: Path) -> None:
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path(data_dir)) as conn:
        conn.executescript(SCHEMA)


def _connect(data_dir: Path) -> sqlite3.Connection:
    init_db(data_dir)
    return sqlite3.connect(db_path(data_dir))


def insert_pending(data_dir: Path, provider: str, url: str, bot_name: str) -> int:
    ts = now_iso()
    with _connect(data_dir) as conn:
        cur = conn.execute(
            "INSERT INTO meetings (provider, url, status, bot_display_name, created_at, updated_at) VALUES (?, ?, 'pending', ?, ?, ?)",
            (provider, url, bot_name, ts, ts),
        )
        return int(cur.lastrowid)


def update_meeting(data_dir: Path, meeting_id: int, **fields) -> None:
    allowed = {"status", "started_at", "ended_at", "audio_path", "title", "error_message",
               "transcript_path", "transcript_text", "summary", "language"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    updates["updated_at"] = now_iso()
    cols = ", ".join(f"{k} = ?" for k in updates)
    with _connect(data_dir) as conn:
        conn.execute(f"UPDATE meetings SET {cols} WHERE id = ?", (*updates.values(), meeting_id))


def get_meeting(data_dir: Path, meeting_id: int) -> dict | None:
    with _connect(data_dir) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    return dict(row) if row else None


def list_meetings(data_dir: Path, limit: int = 100) -> list[dict]:
    with _connect(data_dir) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM meetings ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def set_job(data_dir: Path, meeting_id: int, status: str, last_error: str | None = None, *, increment: bool = False) -> None:
    ts = now_iso()
    with _connect(data_dir) as conn:
        row = conn.execute("SELECT attempts FROM pipeline_jobs WHERE meeting_id = ?", (meeting_id,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO pipeline_jobs (meeting_id, status, attempts, last_error, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (meeting_id, status, 1 if increment else 0, last_error, ts, ts))
        else:
            conn.execute("UPDATE pipeline_jobs SET status = ?, attempts = ?, last_error = ?, updated_at = ? WHERE meeting_id = ?",
                         (status, row[0] + 1 if increment else row[0], last_error, ts, meeting_id))


def get_job(data_dir: Path, meeting_id: int) -> dict | None:
    with _connect(data_dir) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM pipeline_jobs WHERE meeting_id = ?", (meeting_id,)).fetchone()
    return dict(row) if row else None


def get_settings_map(data_dir: Path) -> dict[str, str]:
    with _connect(data_dir) as conn:
        return {k: v for k, v in conn.execute("SELECT key, value FROM settings").fetchall()}


def set_setting(data_dir: Path, key: str, value: str) -> None:
    with _connect(data_dir) as conn:
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def set_settings(data_dir: Path, pairs: dict[str, str]) -> None:
    with _connect(data_dir) as conn:
        for k, v in pairs.items():
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
