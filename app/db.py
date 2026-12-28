"""Acceso SQLite: esquema exacto de docs/CONTRACTS.md."""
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
    allowed = {"status", "started_at", "ended_at", "audio_path", "title", "error_message"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return
    updates["updated_at"] = now_iso()
    cols = ", ".join(f"{k} = ?" for k in updates)
    with _connect(data_dir) as conn:
        conn.execute(f"UPDATE meetings SET {cols} WHERE id = ?", (*updates.values(), meeting_id))
