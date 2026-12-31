"""Pipeline post-grabación: STT (whisper remoto | tinyasr embebido) + resumen LLM + persistencia.

Contratos: docs/CONTRACTS.md (env y esquema de meetings) + tabla pipeline_jobs
añadida en app/db.py. Sin red externa en los tests: httpx se parchea.
"""
import json
import re
import subprocess
import time
from pathlib import Path

import httpx

from . import db, stt
from .config import Settings, get_settings

_MAX_RETRIES = 3
_BASE_DELAY = 0.5


def _retry(fn, *, attempts: int = _MAX_RETRIES, label: str = "request"):
    last: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # httpx.HTTPError, TimeoutError, ...
            last = exc
            if i + 1 < attempts:
                time.sleep(_BASE_DELAY * (2 ** i))
    raise last  # type: ignore[misc]


def _duration_seconds(path: Path) -> float | None:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                             capture_output=True, text=True, timeout=30)
        return float(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None
    except Exception:
        # Fallback: ffmpeg -i imprime Duration en stderr
        try:
            out = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path)], capture_output=True, text=True, timeout=30)
            m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out.stderr)
            if m:
                return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        except Exception:
            pass
    return None


def _detect_silences(path: Path) -> list[tuple[float, float]]:
    """Silences vía ffmpeg silencedetect (informativo para el corte)."""
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "silencedetect=noise=-40dB:d=0.5", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=60)
        starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", out.stderr)]
        ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", out.stderr)]
        return list(zip(starts, ends))
    except Exception:
        return []


def split_audio(path: Path, dest_dir: Path, chunk_seconds: int = 1500) -> list[Path]:
    """Trocea en WAV PCM 16 kHz mono de <=chunk_seconds. Devuelve lista ordenada.

    Usa el muxer segment de ffmpeg. Si el audio cabe en un chunk, lo convierte
    a WAV y devuelve ese único archivo (no reenvía el formato original).
    """
    chunk_seconds = max(30, int(chunk_seconds))
    dest_dir.mkdir(parents=True, exist_ok=True)
    duration = _duration_seconds(path)
    _detect_silences(path)  # se consulta; el corte se mantiene en fronteras fijas por determinismo
    if duration is not None and duration <= chunk_seconds:
        out = dest_dir / "chunk-000.wav"
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
                        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(out)], check=True, timeout=120)
        return [out]
    pattern = dest_dir / "chunk-%03d.wav"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
                    "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
                    "-f", "segment", "-segment_time", str(chunk_seconds), "-reset_timestamps", "1", str(pattern)],
                   check=True, timeout=300)
    chunks = sorted(dest_dir.glob("chunk-*.wav"))
    if not chunks:
        raise ValueError(f"ffmpeg no produjo chunks de {path}")
    return chunks


def _transcribe_one(path: Path, settings: Settings) -> str:
    """Un chunk → texto, con el backend de STT_BACKEND (whisper remoto | tinyasr embebido)."""
    return stt.transcribe_chunk(path, settings)


def transcribe_file(path: Path, settings: Settings, *, chunk_seconds: int | None = None) -> str:
    """Transcribe (troceando si hace falta) y concatena en orden."""
    cs = chunk_seconds if chunk_seconds is not None else settings.whisper_chunk_seconds
    tmp = settings.data_dir / "tmp" / f"pipeline-{path.stem}"
    chunks = split_audio(path, tmp, chunk_seconds=cs)
    try:
        parts = [_transcribe_one(c, settings) for c in chunks]
        return " ".join(p for p in parts if p).strip()
    finally:
        for c in chunks:
            try: c.unlink(missing_ok=True)
            except Exception: pass


def transcribe_segments_file(path: Path, settings: Settings, *, chunk_seconds: int | None = None) -> list[dict]:
    """Transcripción CON timestamps por segmento (Whisper verbose_json).

    Trocea igual que ``transcribe_file`` pero conserva los timestamps de cada
    segmento, desplazados por la duración real de los chunks anteriores, para
    poder alinear con la línea de tiempo de hablantes del DOM. Devuelve
    ``[{start, end, text}]`` en segundos relativos al inicio del audio."""
    cs = chunk_seconds if chunk_seconds is not None else settings.whisper_chunk_seconds
    tmp = settings.data_dir / "tmp" / f"pipeline-seg-{path.stem}"
    chunks = split_audio(path, tmp, chunk_seconds=cs)
    try:
        out: list[dict] = []
        offset = 0.0
        for c in chunks:
            for s in stt.transcribe_segments(c, settings):
                out.append({"start": offset + float(s.get("start") or 0.0),
                            "end": offset + float(s.get("end") or 0.0),
                            "text": str(s.get("text") or "").strip()})
            dur = _duration_seconds(c)
            offset += dur if dur else 0.0
        return [s for s in out if s["text"]]
    finally:
        for c in chunks:
            try: c.unlink(missing_ok=True)
            except Exception: pass


def _epoch_from_iso(iso: str | None) -> float | None:
    """'2026-12-31T20:23:39+01:00' → epoch (None si no parsea)."""
    if not iso:
        return None
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(iso)).timestamp()
    except Exception:
        return None


def attribute_segments(segments: list[dict], timeline: list[dict] | None,
                       started_epoch: float | None, *, tolerance: float = 10.0) -> list[dict]:
    """Cruza segmentos Whisper (start/end relativos al audio grabado) con la
    línea de tiempo del DOM (``[{t: epoch, name}]``, t absoluto).

    El hablante de un segmento = la última entrada de la línea de tiempo cuyo
    t <= midpoint del segmento en tiempo absoluto (+tolerancia: la detección
    del DOM puede ir con retardo). Sin entrada → speaker None (NUNCA se
    inventa un hablante). Devuelve ``[{speaker, start, end, text}]``."""
    segs = segments or []
    if not timeline or started_epoch is None:
        return [{"speaker": None, "start": s.get("start"), "end": s.get("end"), "text": s.get("text")} for s in segs]
    tl = sorted((e for e in timeline if isinstance(e, dict) and e.get("t") is not None and e.get("name")),
                key=lambda e: float(e["t"]))
    if not tl:
        return [{"speaker": None, "start": s.get("start"), "end": s.get("end"), "text": s.get("text")} for s in segs]
    out = []
    for s in segs:
        mid = started_epoch + (float(s.get("start") or 0.0) + float(s.get("end") or 0.0)) / 2.0
        speaker = None
        for e in tl:  # tl ordenada: la última que cumpla gana
            if float(e["t"]) <= mid + tolerance:
                speaker = str(e["name"])
        out.append({"speaker": speaker, "start": s.get("start"), "end": s.get("end"), "text": s.get("text")})
    return out


def attributed_transcript_text(attributed: list[dict]) -> str:
    """"quién dijo qué" en texto: 'NOMBRE: …' por turnos (segmentos consecutivos
    del mismo hablante fusionados; sin hablante → texto a secas)."""
    lines: list[str] = []
    last: str | None = None
    for a in attributed:
        text = str(a.get("text") or "").strip()
        if not text:
            continue
        spk = a.get("speaker")
        if spk and spk == last and lines:
            lines[-1] += " " + text
        else:
            lines.append(f"{spk}: {text}" if spk else text)
            last = spk
    return "\n".join(lines)


def _repair_json(text: str) -> str:
    """Repara un JSON truncado por max_tokens: cierra la cadena/parentesis
    abiertos y descarta el último elemento incompleto (reunión 35: el acta
    de 30 min superaba llm_max_tokens → 'Unterminated string' → error)."""
    s = text.rstrip()
    if s.endswith("}"):
        return s
    # ¿Dentro de una cadena? (comillas impares fuera de escape)
    in_str = False
    esc = False
    for ch in s:
        if esc:
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == '"':
            in_str = not in_str
    if in_str:
        s += '"'
    # Cierra corchetes/llaves abiertos (orden simple: cuenta)
    opens = []
    in_str = False
    esc = False
    for ch in s:
        if esc:
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == '"':
            in_str = not in_str
        elif not in_str:
            if ch in "{[":
                opens.append(ch)
            elif ch in "}]":
                if opens:
                    opens.pop()
    for ch in reversed(opens):
        s += "}" if ch == "{" else "]"
    return s


def _loads_summary(content: str) -> dict:
    """json.loads con reparación de truncado por max_tokens."""
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        return json.loads(_repair_json(content))


def _validate_summary(obj) -> dict:
    if not isinstance(obj, dict):
        raise ValueError("resumen no es un objeto JSON")
    title = str(obj.get("title") or "").strip()[:120]
    def _str_list(v): return [str(x) for x in v] if isinstance(v, list) else []
    items = []
    for it in (obj.get("action_items") if isinstance(obj.get("action_items"), list) else []):
        if isinstance(it, dict) and "text" in it:
            items.append({"text": str(it["text"]), "assignee": it.get("assignee") if isinstance(it.get("assignee"), str) else None})
    said = []
    for it in (obj.get("who_said_what") if isinstance(obj.get("who_said_what"), list) else []):
        if isinstance(it, dict) and "point" in it:
            said.append({"speaker": str(it.get("speaker") or ""), "point": str(it["point"])[:400]})
    return {"title": title, "participants": _str_list(obj.get("participants")),
            "key_points": _str_list(obj.get("key_points")), "decisions": _str_list(obj.get("decisions")),
            "who_said_what": said, "action_items": items}


def summarize(transcript: str, settings: Settings, participants: list[str] | None = None,
              attributed: bool = False) -> dict:
    """LLM OpenAI-compatible. Respuesta JSON única, en el idioma de la reunión.
    ``participants``: lista real capturada de la plataforma (el worker abre el
    panel de gente al entrar) — alimenta el prompt para no inventar asistentes.
    ``attributed``: la transcripción viene etiquetada 'NOMBRE: …' con el
    hablante REAL trackeado por DOM → el acta debe atribuir SOLO con esos
    nombres (who_said_what con datos reales, nunca inventados)."""
    if not settings.llm_base_url or not settings.llm_model or not settings.llm_api_key:
        raise RuntimeError("LLM_BASE_URL/LLM_MODEL/LLM_API_KEY no configurados")
    part_txt = ""
    if participants:
        part_txt = ("\nParticipantes REALES de la reunión (capturados de la plataforma, no los inventes): "
                    + ", ".join(participants) + ".")
    att_txt = ""
    if attributed:
        att_txt = ("\n- who_said_what: la transcripción viene etiquetada como 'NOMBRE: texto' con el hablante REAL "
                   "detectado por la plataforma. USA EXCLUSIVAMENTE esos nombres como 'speaker' (cópialos tal cual) "
                   "y resume sus intervenciones. Los segmentos SIN etiqueta no los atribuyas a nadie. "
                   "No inventes hablantes ni asignes frases a personas que no hayan dicho nada.")
    def _do() -> dict:
        r = httpx.post(f"{settings.llm_base_url}/chat/completions",
                       headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                       json={"model": settings.llm_model, "temperature": settings.llm_temperature,
                             "max_tokens": settings.llm_max_tokens,
                             "messages": [
                                 {"role": "system", "content": "Eres un asistente que resume reuniones. Responde ÚNICAMENTE con un objeto JSON válido, sin texto extra. Mantén el idioma de la transcripción."},
                                 {"role": "user", "content": (
                                     "Resume la siguiente transcripción de una reunión (acta). Devuelve exactamente este JSON: "
                                     '{"title": string (máx. 120 caracteres), "participants": [string], '
                                     '"key_points": [string], "decisions": [string], '
                                     '"who_said_what": [{"speaker": string, "point": string}], '
                                     '"action_items": [{"text": string, "assignee": string|null}]}.\n'
                                     "- participants: los asistentes que estuvieron en la reunión (usa la lista real si se da; si no, los que se deduzcan de la transcripción).\n"
                                     "- who_said_what: quién ha dicho qué — cuando la transcripción permita identificar hablantes (nombres mencionados, turnos); si no se puede atribuir con fiabilidad, deja la lista vacía.\n"
                                     + att_txt +
                                     "- No inventes participantes ni decisiones. No inventes hablantes." + part_txt + "\n\n" + transcript)}]},
                       timeout=120)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"].strip()
        # Tolerancia a fences ```json ... ```
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content).rstrip("`").strip()
        return _validate_summary(_loads_summary(content))
    return _retry(_do, label="llm")


def process_meeting(meeting_id: int, settings: Settings | None = None) -> dict:
    """Ejecuta transcripción + resumen. Idempotente: si ya está done, no hace nada.
    Reutiliza transcript_text existente para reintentar solo el resumen."""
    settings = settings or get_settings()
    row = db.get_meeting(settings.data_dir, meeting_id)
    if row is None:
        raise LookupError(f"meeting {meeting_id} no existe")
    if row["status"] == "done":
        return {"id": meeting_id, "status": "done", "already_done": True}
    if not row.get("audio_path") and not row.get("transcript_text"):
        raise ValueError(f"meeting {meeting_id} sin audio ni transcripción")
    db.set_job(settings.data_dir, meeting_id, "recorded", increment=True)
    try:
        transcript = row.get("transcript_text") or ""
        timeline = None
        try:
            timeline = json.loads(row["speaker_timeline"]) if row.get("speaker_timeline") else None
        except Exception:
            timeline = None
        attributed = False
        if not transcript:
            db.set_job(settings.data_dir, meeting_id, "transcribing")
            db.update_meeting(settings.data_dir, meeting_id, status="processing", error_message=None)
            audio = Path(row["audio_path"])
            if not audio.exists():
                raise FileNotFoundError(f"audio no encontrado: {audio}")
            if timeline:
                # Path de atribución: Whisper verbose_json (timestamps) +
                # línea de tiempo del DOM → 'NOMBRE: texto'. Si falla, se
                # degrada al path normal (transcripción sin atribuir).
                try:
                    segs = transcribe_segments_file(audio, settings)
                    started_epoch = _epoch_from_iso(row.get("started_at"))
                    att = attribute_segments(segs, timeline, started_epoch)
                    transcript = attributed_transcript_text(att)
                    attributed = bool(transcript) and any(a.get("speaker") for a in att)
                except Exception as exc:
                    print(f"[pipeline] attribution fallback ({exc})", flush=True)
                    transcript = ""
            if not transcript:
                transcript = transcribe_file(audio, settings)
            if not transcript:
                raise ValueError("transcripción vacía")
            tdir = settings.data_dir / "transcripts"; tdir.mkdir(parents=True, exist_ok=True)
            tpath = tdir / f"{meeting_id}.txt"
            tpath.write_text(transcript, encoding="utf-8")
            db.update_meeting(settings.data_dir, meeting_id, transcript_path=str(tpath), transcript_text=transcript)
        db.set_job(settings.data_dir, meeting_id, "summarizing")
        participants = None
        try:
            participants = json.loads(row["participants"]) if row.get("participants") else None
        except Exception:
            participants = None
        if not attributed and timeline:
            # Transcripción ya existente (reintento del resumen): detectar si
            # está etiquetada para activar el prompt de atribución.
            attributed = bool(re.search(r"^.{1,60}: ", transcript, re.M))
        summary = summarize(transcript, settings, participants=participants, attributed=attributed)
        db.update_meeting(settings.data_dir, meeting_id, title=summary["title"], summary=json.dumps(summary, ensure_ascii=False),
                          status="done", error_message=None)
        db.set_job(settings.data_dir, meeting_id, "done")
        return {"id": meeting_id, "status": "done"}
    except Exception as exc:
        db.set_job(settings.data_dir, meeting_id, "error", last_error=str(exc)[:500])
        db.update_meeting(settings.data_dir, meeting_id, status="error", error_message=str(exc)[:500])
        raise


def cleanup_old_audio(settings: Settings | None = None) -> dict:
    """Borra audio y transcript crudo con antigüedad > AUDIO_RETENTION_DAYS (por mtime).
    Conserva transcript_text y summary en SQLite."""
    settings = settings or get_settings()
    import time as _t
    cutoff = _t.time() - settings.audio_retention_days * 86400
    removed = 0
    for sub in ("audio", "transcripts"):
        d = settings.data_dir / sub
        if d.is_dir():
            for f in d.iterdir():
                try:
                    if f.is_file() and f.stat().st_mtime < cutoff:
                        f.unlink(); removed += 1
                except OSError: pass
    # Limpia rutas ya inexistentes, conservando texto/resumen
    try:
        import sqlite3
        with sqlite3.connect(db.db_path(settings.data_dir)) as conn:
            rows = conn.execute("SELECT id, audio_path, transcript_path FROM meetings WHERE audio_path IS NOT NULL OR transcript_path IS NOT NULL").fetchall()
            for mid, ap, tp in rows:
                upd = {}
                if ap and not Path(ap).exists(): upd["audio_path"] = None
                if tp and not Path(tp).exists(): upd["transcript_path"] = None
                if upd: db.update_meeting(settings.data_dir, mid, **upd)
    except Exception: pass
    return {"removed": removed}
