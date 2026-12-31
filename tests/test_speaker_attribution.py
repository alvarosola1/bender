"""Atribución de hablante: tracker DOM (worker) + alineación (pipeline) sin red.

El selector del resaltado de 'hablante activo' de Teams se verifica en vivo
(PASO 0); aquí se testea la lógica con mocks: detección → línea de tiempo →
alineación con segmentos Whisper → transcript 'NOMBRE: texto' → prompt LLM.
"""
import asyncio
import json

import pytest

from app import db, pipeline, stt, worker
from app.config_loader import Settings


# --- Alineación (pipeline.attribute_segments) --------------------------------

def test_attribute_segments_basic():
    started = 1000.0
    timeline = [{"t": 1000.0, "name": "ANA"}, {"t": 1030.0, "name": "LUIS"}]
    segs = [
        {"start": 0.0, "end": 10.0, "text": "hola"},      # mid=1005 → ANA
        {"start": 35.0, "end": 40.0, "text": "adiós"},    # mid=1037.5 → LUIS
    ]
    att = pipeline.attribute_segments(segs, timeline, started)
    assert [a["speaker"] for a in att] == ["ANA", "LUIS"]


def test_attribute_segments_no_timeline_yields_none():
    segs = [{"start": 0.0, "end": 5.0, "text": "x"}]
    att = pipeline.attribute_segments(segs, None, 1000.0)
    assert att[0]["speaker"] is None
    att2 = pipeline.attribute_segments(segs, [{"t": 1.0, "name": "ANA"}], None)
    assert att2[0]["speaker"] is None


def test_attribute_segments_tolerance_covers_dom_lag():
    """La detección del DOM puede ir con retardo: una entrada hasta
    `tolerance` s DESPUÉS del midpoint aún atribuye."""
    started = 1000.0
    timeline = [{"t": 1012.0, "name": "ANA"}]
    segs = [{"start": 0.0, "end": 10.0, "text": "x"}]  # mid=1005, t=1012 <= 1005+10
    att = pipeline.attribute_segments(segs, timeline, started)
    assert att[0]["speaker"] == "ANA"
    # Fuera de tolerancia → None (nunca se inventa)
    timeline2 = [{"t": 1050.0, "name": "ANA"}]
    att2 = pipeline.attribute_segments(segs, timeline2, started)
    assert att2[0]["speaker"] is None


def test_attributed_transcript_text_merges_turns():
    att = [
        {"speaker": "ANA", "start": 0, "end": 1, "text": "hola"},
        {"speaker": "ANA", "start": 1, "end": 2, "text": "qué tal"},
        {"speaker": "LUIS", "start": 2, "end": 3, "text": "bien"},
        {"speaker": None, "start": 3, "end": 4, "text": "ruido"},
    ]
    txt = pipeline.attributed_transcript_text(att)
    assert txt == "ANA: hola qué tal\nLUIS: bien\nruido"


def test_epoch_from_iso():
    assert pipeline._epoch_from_iso("2026-12-31T20:23:39+01:00") == pytest.approx(
        __import__("datetime").datetime(2026, 12, 31, 20, 23, 39,
                                        tzinfo=__import__("datetime").timezone(__import__("datetime").timedelta(hours=1))).timestamp())
    assert pipeline._epoch_from_iso(None) is None
    assert pipeline._epoch_from_iso("basura") is None


# --- Tracker DOM (worker._track_speakers) ------------------------------------

class _FakePage:
    def __init__(self, hits):
        self.hits = list(hits)
        self.probed = False

    async def evaluate(self, script, *args):
        s = str(script)
        if s.lstrip().startswith("s =>"):  # inyección de selectores (window.__spk = s)
            return None
        if "speak|active|highlight" in s:  # probe JS (PASO 0)
            self.probed = True
            return []
        # detect JS: devuelve el siguiente hit (agotado → None)
        if self.hits:
            return self.hits.pop(0)
        return None


def test_track_speakers_persists_timeline(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    mid = db.insert_pending(data_dir, "teams", "https://teams.live.com/meet/123", "Bender")
    page = _FakePage([
        {"name": "ANA", "strategy": "selector", "selector": "[data-tid*=speaking]"},
        {"name": "ANA", "strategy": "selector", "selector": "[data-tid*=speaking]"},
        {"name": "LUIS", "strategy": "selector", "selector": "[data-tid*=speaking]"},
    ])

    async def _run():
        monkeypatch.setattr(worker, "_SPEAKER_POLL_SECONDS", 0.01)
        # _detect_active_speaker inyecta selectores + evalúa; con _FakePage
        # basta dejar que el loop real corra contra el page falso.
        task = asyncio.create_task(worker._track_speakers(page, data_dir, mid))
        await asyncio.sleep(0.3)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())
    row = db.get_meeting(data_dir, mid)
    tl = json.loads(row["speaker_timeline"])
    assert [e["name"] for e in tl] == ["ANA", "LUIS"]  # solo cambios de hablante
    assert all(isinstance(e["t"], float) for e in tl)


def test_speaker_selectors_override_first(monkeypatch):
    monkeypatch.setenv("SPEAKER_SELECTOR", "[data-mio='habla']")
    sels = worker._speaker_selectors()
    assert sels[0] == "[data-mio='habla']"
    assert sels[-1] == worker._SPEAKER_SELECTORS_DEFAULT[-1]


# --- STT con timestamps (stt.transcribe_segments) -----------------------------

def _settings(tmp_path, **kw) -> Settings:
    defaults = dict(whisper_url="http://whisper.test:1", whisper_model="m",
                    whisper_api_key="", whisper_language="es", whisper_chunk_seconds=1500,
                    stt_backend="tinyasr")
    defaults.update(kw)
    return Settings(**defaults)


def test_transcribe_segments_verbose_json(tmp_path, monkeypatch):
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFFxxxx")
    captured = {}

    class _R:
        def json(self):
            return {"segments": [
                {"start": 1.0, "end": 4.5, "text": " hola "},
                {"start": 5.0, "end": 9.0, "text": " .adios"},
                {"start": 9.5, "end": 10.0, "text": "   "},
            ]}

        def raise_for_status(self):
            pass

    def _post(url, **kw):
        captured["url"] = url
        captured["kw"] = kw
        return _R()

    monkeypatch.setattr(stt.httpx, "post", _post)
    segs = stt.transcribe_segments(wav, _settings(tmp_path))
    assert captured["kw"]["data"]["response_format"] == "verbose_json"
    assert captured["kw"]["data"]["timestamp_granularities[]"] == "segment"
    assert captured["kw"]["data"]["language"] == "es"
    assert segs == [{"start": 1.0, "end": 4.5, "text": "hola"},
                    {"start": 5.0, "end": 9.0, "text": ".adios"}]  # vacíos fuera


# --- Prompt LLM con atribución -------------------------------------------------

def test_summarize_attributed_prompt(tmp_path, monkeypatch):
    captured = {}

    class _R:
        def json(self):
            return {"choices": [{"message": {"content": json.dumps({
                "title": "t", "participants": [], "key_points": [],
                "decisions": [], "who_said_what": [{"speaker": "ANA", "point": "p"}],
                "action_items": []})}}]}

        def raise_for_status(self):
            pass

    def _post(url, **kw):
        captured["kw"] = kw
        return _R()

    monkeypatch.setattr(pipeline.httpx, "post", _post)
    s = _settings(tmp_path, llm_base_url="http://llm.test:1/v1", llm_model="m",
                  llm_api_key="***", llm_max_tokens=512)
    out = pipeline.summarize("ANA: hola", s, participants=["ANA"], attributed=True)
    msg = captured["kw"]["json"]["messages"][1]["content"]
    assert "ANA" in msg and "hablante REAL" in msg
    assert out["who_said_what"] == [{"speaker": "ANA", "point": "p"}]
    # Sin attributed → el prompt no lleva la instrucción de atribución
    pipeline.summarize("hola", s, attributed=False)
    msg2 = captured["kw"]["json"]["messages"][1]["content"]
    assert "hablante REAL" not in msg2