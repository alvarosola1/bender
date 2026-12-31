import sqlite3
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

from .paths import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, provider TEXT NOT NULL CHECK (provider IN ('meet','teams')), url TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','processing','done','error')), started_at TEXT, ended_at TEXT, bot_display_name TEXT NOT NULL DEFAULT 'Bender', audio_path TEXT, transcript_path TEXT, transcript_text TEXT, summary TEXT, language TEXT, error_message TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_meetings_created_at ON meetings (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_meetings_status ON meetings (status);
CREATE TABLE IF NOT EXISTS pipeline_jobs (meeting_id INTEGER PRIMARY KEY REFERENCES meetings(id) ON DELETE CASCADE, status TEXT NOT NULL DEFAULT 'recorded' CHECK (status IN ('recorded','transcribing','summarizing','done','error')), attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS meetings_fts USING fts5(id UNINDEXED, text);
"""
def normalize_text(text):
    if not text: return ''
    d=unicodedata.normalize('NFKD', text); return ''.join(c for c in d if not unicodedata.combining(c)).lower()
def _rebuild_fts(conn):
    try:
        conn.execute('DELETE FROM meetings_fts')
        for mid,title,summary,transcript in conn.execute('SELECT id,title,summary,transcript_text FROM meetings').fetchall():
            conn.execute('INSERT INTO meetings_fts (id,text) VALUES (?,?)',(mid, normalize_text(f'{title or ""} {summary or ""} {transcript or ""}')))
    except sqlite3.Error: pass
def now_iso(tz_name='Europe/Madrid'):
    try: return datetime.now(ZoneInfo(tz_name)).isoformat()
    except Exception: return datetime.now().isoformat()
def init_db(data_dir=None):
    with sqlite3.connect(db_path(data_dir)) as conn: conn.executescript(SCHEMA)
    with sqlite3.connect(db_path(data_dir)) as conn:
        try: conn.execute("ALTER TABLE meetings ADD COLUMN participants TEXT")  # lista JSON capturada al entrar
        except Exception: pass
        try: conn.execute("ALTER TABLE meetings ADD COLUMN speaker_timeline TEXT")  # [{t: epoch, name}] tracked por DOM
        except Exception: pass
        _rebuild_fts(conn)
def _connect(data_dir):
    init_db(data_dir); return sqlite3.connect(db_path(data_dir))
def insert_pending(data_dir, provider, url, bot_name):
    ts=now_iso()
    with _connect(data_dir) as conn:
        cur=conn.execute("INSERT INTO meetings (provider,url,status,bot_display_name,created_at,updated_at) VALUES (?,?,'pending',?,?,?)",(provider,url,bot_name,ts,ts)); mid=int(cur.lastrowid); _rebuild_fts(conn); return mid
def update_meeting(data_dir, meeting_id, **fields):
    allowed={'status','started_at','ended_at','audio_path','title','error_message','transcript_path','transcript_text','summary','language','participants','speaker_timeline'}
    updates={k:v for k,v in fields.items() if k in allowed}
    if not updates: return
    updates['updated_at']=now_iso(); cols=', '.join(f'{k} = ?' for k in updates)
    with _connect(data_dir) as conn: conn.execute(f'UPDATE meetings SET {cols} WHERE id = ?', (*updates.values(), meeting_id)); _rebuild_fts(conn)
def get_meeting(data_dir, meeting_id):
    with _connect(data_dir) as conn:
        conn.row_factory=sqlite3.Row; row=conn.execute('SELECT * FROM meetings WHERE id = ?', (meeting_id,)).fetchone()
    return dict(row) if row else None
def list_meetings(data_dir, limit=100):
    with _connect(data_dir) as conn:
        conn.row_factory=sqlite3.Row; return [dict(r) for r in conn.execute('SELECT * FROM meetings ORDER BY created_at DESC LIMIT ?', (limit,)).fetchall()]
def set_job(data_dir, meeting_id, status, last_error=None, *, increment=False):
    ts=now_iso()
    with _connect(data_dir) as conn:
        row=conn.execute('SELECT attempts FROM pipeline_jobs WHERE meeting_id = ?', (meeting_id,)).fetchone()
        if row is None: conn.execute('INSERT INTO pipeline_jobs (meeting_id,status,attempts,last_error,created_at,updated_at) VALUES (?,?,?,?,?,?)',(meeting_id,status,1 if increment else 0,last_error,ts,ts))
        else: conn.execute('UPDATE pipeline_jobs SET status=?, attempts=?, last_error=?, updated_at=? WHERE meeting_id=?',(status, row[0]+1 if increment else row[0], last_error, ts, meeting_id))
def get_job(data_dir, meeting_id):
    with _connect(data_dir) as conn:
        conn.row_factory=sqlite3.Row; return dict(row) if (row:=conn.execute('SELECT * FROM pipeline_jobs WHERE meeting_id = ?', (meeting_id,)).fetchone()) else None
def mark_orphans_error(data_dir, message):
    """Meetings colgados en pending/processing al arrancar (el worker moría con
    el cgroup de systemd en un restart): pasan a error con el motivo."""
    with _connect(data_dir) as conn:
        cur=conn.execute("UPDATE meetings SET status='error', error_message=?, updated_at=? WHERE status IN ('pending','processing')",(message,now_iso())); n=cur.rowcount
    if n: _rebuild_fts(_connect(data_dir))
    return n
def get_settings_map(data_dir):
    with _connect(data_dir) as conn: return {k:v for k,v in conn.execute('SELECT key,value FROM settings').fetchall()}
def set_setting(data_dir, key, value):
    with _connect(data_dir) as conn: conn.execute('INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))
def set_settings(data_dir, pairs):
    with _connect(data_dir) as conn:
        for k,v in pairs.items(): conn.execute('INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(k,v))
