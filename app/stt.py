"""Backends de transcripción (STT) de Bender.

Dos motores detrás de la misma interfaz (`transcribe_chunk`):

- **whisper** (defecto): servidor remoto compatible con la API de OpenAI
  (`POST /v1/audio/transcriptions`). Config: `WHISPER_*`.
- **tinyasr**: TinyASR embebido — librería Rust (Zipformer INT4, pack es de
  ~31 MiB, GPLv3+) con C API, expuesta por `tinyasr_cli` (wrapper C sobre
  `include/tinyasr.h`) e invocada como **subproceso dentro del mismo
  contenedor**. Sin servidor ni red. Config: `TINYASR_*`.

TinyASR espera WAV 16 kHz mono (PCM16 o float32); `split_audio` de
`pipeline.py` ya produce exactamente ese formato. Un idioma por
reconocimiento (`TINYASR_LANGUAGE`): tinyasr no autodetecta idioma.

Rollback: `STT_BACKEND=whisper` (UI de configuración o `.env` + reinicio del
servicio). Instalación del motor en el contenedor: `scripts/install-tinyasr.sh`.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import httpx

from .config import Settings

_MAX_RETRIES = 3
_BASE_DELAY = 0.5


def _retry(fn, *, attempts: int = _MAX_RETRIES, label: str = "stt"):
    last: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # httpx.HTTPError, TimeoutError, OSError, ...
            last = exc
            if i + 1 < attempts:
                time.sleep(_BASE_DELAY * (2 ** i))
    raise last  # type: ignore[misc]


def _transcribe_whisper(path: Path, settings: Settings) -> str:
    if not settings.whisper_url or not settings.whisper_model:
        raise RuntimeError("WHISPER_URL/WHISPER_MODEL no configurados")
    base = settings.whisper_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    headers = {"Authorization": f"Bearer {settings.whisper_api_key}"} if settings.whisper_api_key else {}
    data: dict = {"model": settings.whisper_model, "response_format": "text"}
    if settings.whisper_language and settings.whisper_language != "auto":
        data["language"] = settings.whisper_language
    with path.open("rb") as fh:
        r = httpx.post(f"{base}/v1/audio/transcriptions",
                       files={"file": (path.name, fh)}, data=data, headers=headers, timeout=120)
    r.raise_for_status()
    return r.text.strip()


def transcribe_segments(path: Path, settings: Settings) -> list[dict]:
    """Whisper remoto CON timestamps por segmento (response_format=verbose_json).

    Path del atribución de hablantes: la línea de tiempo del DOM dice QUIÉN
    habla y este path da el TEXTO con start/end para alinear. Devuelve
    ``[{start, end, text}]`` en segundos relativos al audio. El backend por
    defecto (STT_BACKEND) no se toca: tinyasr sigue siendo el path normal.
    Verificado en vivo (reunión 54, faster-whisper-large-v3-turbo en
    192.168.18.33:8001): verbose_json + timestamp_granularities[]=segment
    devuelve segments con start/end."""
    if not settings.whisper_url or not settings.whisper_model:
        raise RuntimeError("WHISPER_URL/WHISPER_MODEL no configurados")
    base = settings.whisper_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    headers = {"Authorization": f"Bearer {settings.whisper_api_key}"} if settings.whisper_api_key else {}
    data: dict = {"model": settings.whisper_model, "response_format": "verbose_json",
                  "timestamp_granularities[]": "segment"}
    if settings.whisper_language and settings.whisper_language != "auto":
        data["language"] = settings.whisper_language
    with path.open("rb") as fh:
        r = httpx.post(f"{base}/v1/audio/transcriptions",
                       files={"file": (path.name, fh)}, data=data, headers=headers, timeout=300)
    r.raise_for_status()
    obj = r.json()
    segs: list[dict] = []
    for s in (obj.get("segments") or []):
        if not isinstance(s, dict):
            continue
        text = str(s.get("text") or "").strip()
        if text:
            segs.append({"start": float(s.get("start") or 0.0),
                         "end": float(s.get("end") or 0.0),
                         "text": text})
    return segs


def _transcribe_tinyasr(path: Path, settings: Settings) -> str:
    cli = Path(settings.tinyasr_cli or "/opt/bender/bin/tinyasr_cli")
    models = Path(settings.tinyasr_models_dir or "/opt/bender/models")
    if not cli.exists():
        raise RuntimeError(f"tinyasr_cli no existe: {cli} (STT_BACKEND=tinyasr; instalar con scripts/install-tinyasr.sh)")
    if not any(models.glob("*.tzf")):
        raise RuntimeError(f"sin modelo .tzf en {models} (TINYASR_MODELS_DIR)")
    lang = (settings.tinyasr_language or "es").strip() or "es"
    cmd = [str(cli), "--models", str(models), "--lang", lang,
           "--beam", str(settings.tinyasr_beam), "--json"]
    if settings.tinyasr_threads > 0:
        cmd += ["--threads", str(settings.tinyasr_threads)]
    if settings.tinyasr_para:
        cmd += ["--para"]
    cmd.append(str(path))
    r = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=settings.tinyasr_timeout_seconds)
    if r.returncode != 0:
        raise RuntimeError(f"tinyasr_cli rc={r.returncode}: {(r.stderr or '').strip()[-400:]}")
    try:
        obj = json.loads(r.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"tinyasr_cli respondió JSON inválido: {exc}") from exc
    return str(obj.get("text", "")).strip()


def transcribe_chunk(path: Path, settings: Settings) -> str:
    """Transcribe un chunk de audio con el backend configurado (STT_BACKEND)."""
    backend = (settings.stt_backend or "whisper").strip().lower()
    if backend == "tinyasr":
        return _retry(lambda: _transcribe_tinyasr(path, settings), label="tinyasr")
    if backend == "whisper":
        return _retry(lambda: _transcribe_whisper(path, settings), label="whisper")
    raise RuntimeError(f"STT_BACKEND desconocido: {backend!r} (whisper | tinyasr)")