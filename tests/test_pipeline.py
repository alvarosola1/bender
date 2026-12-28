"""Tests del pipeline: Whisper y LLM mockeados (sin red externa)."""
import json
import subprocess
from pathlib import Path

import pytest

from app import db, pipeline
from app.config import Settings


def _settings(tmp_path: Path) -> Settings:
    return Settings(bot_display_name="Bender", bot_avatar_path=None, data_dir=tmp_path,
                    whisper_url="http://whisper.test", whisper_model="small", whisper_api_key="",
                    whisper_language="auto", llm_base_url="http://llm.test/v1", llm_model="mock-llm",
                    llm_api_key="k", llm_temperature=0.2, llm_max_tokens=1024, audio_retention_days=7)


def _make_wav(path: Path, seconds: int = 4) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                    "-i", f"sine=frequency=440:duration={seconds}", "-ar", "16000", "-ac", "1",
                    "-c:a", "pcm_s16le", str(path)], check=True)


class _Resp:
    def __init__(self, text="", status=200, payload=None, headers=None):
        self._text, self.status_code, self._payload = text, status, payload
        self.headers = headers or {"content-type": "text/plain"}
    def raise_for_status(self):
        if self.status_code >= 400: raise RuntimeError(f"HTTP {self.status_code}")
    @property
    def text(self): return self._text
    def json(self): return self._payload


@pytest.fixture()
def env(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    import httpx as _httpx
    monkeypatch.setattr(_httpx, "post", lambda *a, **k: None)
    return settings


def test_pipeline_es_ok(tmp_path, monkeypatch, env):
    settings = env
    db.init_db(tmp_path)
    audio = tmp_path / "audio.wav"; _make_wav(audio, 3)
    mid = db.insert_pending(tmp_path, "meet", "https://meet.google.com/abc-defg-hij", "Bender")
    db.update_meeting(tmp_path, mid, audio_path=str(audio), status="processing")
    import httpx
    def fake_post(url, **kw):
        if "transcriptions" in url: return _Resp("Hola, revisaremos el presupuesto el lunes.")
        if "chat/completions" in url:
            return _Resp(payload={"choices": [{"message": {"content": json.dumps(
                {"title": "Revisión de presupuesto", "participants": ["Ana"],
                 "key_points": ["Revisar presupuesto"], "decisions": [],
                 "action_items": [{"text": "Enviar presupuesto", "assignee": "Ana"}]})}}]})
        raise AssertionError(url)
    monkeypatch.setattr(httpx, "post", fake_post)
    assert pipeline.process_meeting(mid, settings) == {"id": mid, "status": "done"}
    row = db.get_meeting(tmp_path, mid)
    assert row["status"] == "done" and row["title"] == "Revisión de presupuesto"
    assert "presupuesto" in (row["transcript_text"] or "")
    assert json.loads(row["summary"])["action_items"][0]["assignee"] == "Ana"
    assert db.get_job(tmp_path, mid)["status"] == "done"
    # Idempotente: segunda llamada sin red
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("red")))
    assert pipeline.process_meeting(mid, settings)["already_done"] is True


def test_pipeline_whisper_falla_y_reintenta(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    db.init_db(tmp_path)
    audio = tmp_path / "audio.wav"; _make_wav(audio, 3)
    mid = db.insert_pending(tmp_path, "meet", "https://meet.google.com/abc-defg-hij", "Bender")
    db.update_meeting(tmp_path, mid, audio_path=str(audio), status="processing")
    import time

    import httpx
    monkeypatch.setattr(time, "sleep", lambda *a, **k: None)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(RuntimeError): pipeline.process_meeting(mid, settings)
    assert db.get_meeting(tmp_path, mid)["status"] == "error"
    monkeypatch.setattr(httpx, "post", lambda url, **kw: _Resp("Hello team, we will ship on Friday.")
                        if "transcriptions" in url else _Resp(payload={"choices": [{"message": {"content": json.dumps(
                            {"title": "Ship Friday", "participants": [], "key_points": [], "decisions": [], "action_items": []})}}]}))
    assert pipeline.process_meeting(mid, settings)["status"] == "done"
    assert db.get_meeting(tmp_path, mid)["transcript_text"] == "Hello team, we will ship on Friday."


def test_split_audio(tmp_path):
    src = tmp_path / "long.wav"; _make_wav(src, 130)
    chunks = pipeline.split_audio(src, tmp_path / "chunks", chunk_seconds=60)
    assert len(chunks) >= 2
    assert all(c.exists() for c in chunks)


def test_retention(tmp_path):
    settings = _settings(tmp_path)
    import os
    import time
    d = tmp_path / "audio"; d.mkdir()
    old = d / "old.wav"; old.write_bytes(b"x"); os.utime(old, (time.time() - 10 * 86400, time.time() - 10 * 86400))
    new = d / "new.wav"; new.write_bytes(b"x")
    assert pipeline.cleanup_old_audio(settings)["removed"] == 1
    assert not old.exists() and new.exists()
