"""STT: dispatch de backends (whisper remoto | tinyasr embebido) sin red."""
import json
from pathlib import Path

import pytest

from app import stt
from app.config_loader import Settings


def _settings(tmp_path: Path, **kw) -> Settings:
    defaults = dict(
        whisper_url="http://whisper.test:1", whisper_model="m", whisper_api_key="",
        whisper_language="auto", whisper_chunk_seconds=1500,
        stt_backend="tinyasr",
        tinyasr_cli=str(tmp_path / "cli.sh"),
        tinyasr_models_dir=str(tmp_path / "models"),
        tinyasr_language="es", tinyasr_beam=4, tinyasr_threads=2,
        tinyasr_para=True, tinyasr_timeout_seconds=60,
    )
    defaults.update(kw)
    return Settings(**defaults)


def _fake_cli(tmp_path: Path, body: str, args_out: Path | None = None) -> Path:
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    (models / "en-es-it-pt.tzf").write_bytes(b"\x00fake")
    cli = tmp_path / "cli.sh"
    dump = f'printf "%s\\n" "$@" > {args_out} && ' if args_out else ""
    cli.write_text(f"#!/bin/sh\n{dump}cat <<'EOF'\n{body}\nEOF\n")
    cli.chmod(0o755)
    return cli


def test_tinyasr_backend_dispatch(tmp_path):
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFFxxxx")
    _fake_cli(tmp_path, '{"text": "hola mundo", "lang": "es", "rtf": 0.03}')
    s = _settings(tmp_path)
    assert stt.transcribe_chunk(wav, s) == "hola mundo"


def test_tinyasr_cli_receiving_args(tmp_path):
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFFxxxx")
    args_out = tmp_path / "args.txt"
    _fake_cli(tmp_path, '{"text": "ok"}', args_out)
    stt.transcribe_chunk(wav, _settings(tmp_path))
    args = args_out.read_text().splitlines()
    assert args[0] == "--models" and args[1] == str(tmp_path / "models")
    assert "--lang" in args and "es" in args
    assert "--beam" in args and "4" in args
    assert "--threads" in args and "2" in args
    assert "--para" in args and "--json" in args
    assert args[-1] == str(wav)


def test_tinyasr_missing_cli_raises(tmp_path):
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFF")
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "es.tzf").write_bytes(b"\x00")
    s = _settings(tmp_path)  # cli.sh no existe
    with pytest.raises(RuntimeError, match="tinyasr_cli no existe"):
        stt.transcribe_chunk(wav, s)


def test_tinyasr_missing_model_raises(tmp_path):
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFF")
    _fake_cli(tmp_path, '{"text": "ok"}')
    (tmp_path / "models" / "en-es-it-pt.tzf").unlink()
    s = _settings(tmp_path)
    with pytest.raises(RuntimeError, match="\\.tzf"):
        stt.transcribe_chunk(wav, s)


def test_tinyasr_cli_error_raises(tmp_path):
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFF")
    cli = _fake_cli(tmp_path, "")
    cli.write_text('#!/bin/sh\necho "boom" >&2\nexit 1\n')
    cli.chmod(0o755)
    s = _settings(tmp_path)
    with pytest.raises(RuntimeError, match="boom"):
        stt.transcribe_chunk(wav, s)


def test_whisper_backend_dispatch(tmp_path, monkeypatch):
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFFxxxx")
    captured = {}

    class _R:
        text = "  hola desde whisper  "
        headers = {"content-type": "text/plain"}

        def raise_for_status(self):
            pass

    def _post(url, **kw):
        captured["url"] = url
        captured["kw"] = kw
        return _R()

    monkeypatch.setattr(stt.httpx, "post", _post)
    s = _settings(tmp_path, stt_backend="whisper")
    assert stt.transcribe_chunk(wav, s) == "hola desde whisper"
    assert captured["url"] == "http://whisper.test:1/v1/audio/transcriptions"
    assert captured["kw"]["data"]["model"] == "m"


def test_whisper_url_v1_suffix_deduped(tmp_path, monkeypatch):
    """WHISPER_URL con /v1 final (override de UI) no produce /v1/v1/..."""
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFFxxxx")
    captured = {}

    class _R:
        text = "ok"
        headers = {"content-type": "text/plain"}

        def raise_for_status(self):
            pass

    def _post(url, **kw):
        captured["url"] = url
        return _R()

    monkeypatch.setattr(stt.httpx, "post", _post)
    s = _settings(tmp_path, stt_backend="whisper", whisper_url="http://whisper.test:1/v1/")
    assert stt.transcribe_chunk(wav, s) == "ok"
    assert captured["url"] == "http://whisper.test:1/v1/audio/transcriptions"


def test_unknown_backend_raises(tmp_path):
    wav = tmp_path / "chunk.wav"
    wav.write_bytes(b"RIFF")
    s = _settings(tmp_path, stt_backend="cualquiera")
    with pytest.raises(RuntimeError, match="desconocido"):
        stt.transcribe_chunk(wav, s)
