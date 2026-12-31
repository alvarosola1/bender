"""API y web de Bender: login por cookie firmada, ajustes en caliente, reuniones."""
import asyncio
import hashlib
import hmac
import json
import logging
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles

from . import config_loader, db, pipeline
from .config import check_password, get_settings, password_hash
from .paths import db_path
from .providers import detect_provider, is_valid_meeting_url

log = logging.getLogger("bender")
app = FastAPI(title="Bender")
STATIC_DIR = Path(__file__).resolve().parent / "static"
COOKIE_NAME = "bender_session"
COOKIE_MAX_AGE = 8 * 3600
_processes: dict[int, asyncio.subprocess.Process] = {}

def _sign(payload: str, secret: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()

def _secret(data_dir: Path) -> str:
    password = config_loader._expand_env_value(os.getenv("ADMIN_PASSWORD", ""))
    return hashlib.sha256((os.getenv("ADMIN_USER", "") + "|" + password + "|" + str(data_dir)).encode()).hexdigest()

def _make_cookie(data_dir: Path) -> str:
    exp = int((datetime.now(UTC) + timedelta(seconds=COOKIE_MAX_AGE)).timestamp())
    payload = f"admin:{exp}"
    return f"{payload}.{_sign(payload, _secret(data_dir))}"

def _valid_session(request: Request) -> bool:
    token = request.cookies.get(COOKIE_NAME, "")
    if not token or "." not in token.rsplit(":", 1)[-1]:
        return False
    try:
        payload, sig = token.rsplit(".", 1)
        user, exp_s = payload.split(":", 1)
        if user != "admin" or int(exp_s) < int(datetime.now(UTC).timestamp()):
            return False
        return hmac.compare_digest(sig, _sign(payload, _secret(get_settings().data_dir)))
    except Exception:
        return False

def require_session(request: Request):
    if not _valid_session(request):
        raise HTTPException(401, {"error": "unauthorized"})

@app.on_event("startup")
def _startup_check_db() -> None:
    import sqlite3 as _s
    try:
        path = db_path()
        with _s.connect(path) as conn:
            conn.execute("SELECT 1")
        log.info("startup: bender.db accesible en %s", path)
    except Exception as exc:  # noqa: BLE001
        log.error("startup: no se pudo abrir bender.db (cwd=%s, DATA_DIR=%r, BENDER_DATA_DIR=%r): %s", os.getcwd(), os.getenv("DATA_DIR"), os.getenv("BENDER_DATA_DIR"), exc)


def _process_job_files(jobs_dir: Path, settings) -> int:
    """Consume data/jobs/*.json: el worker los escribe al terminar de grabar;
    aquí se ejecuta transcripción+resumen (idempotente) y se borra el fichero.
    Sin este consumidor, una reunión grabada se quedaba en 'processing' para
    siempre (nadie llamaba al pipeline)."""
    n = 0
    for f in sorted(jobs_dir.glob("*.json")):
        try:
            mid = int(f.stem)
        except ValueError:
            continue
        log.info("jobs_poller: procesando meeting %s", mid)
        try:
            pipeline.process_meeting(mid, settings)
        except Exception as exc:  # noqa: BLE001
            log.error("jobs_poller: meeting %s: %s", mid, exc)
        try:
            f.unlink()
        except Exception:  # noqa: BLE001
            pass
        n += 1
    return n


async def _jobs_poller() -> None:
    settings = get_settings()
    jobs_dir = settings.data_dir / "jobs"
    while True:
        try:
            jobs_dir.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(_process_job_files, jobs_dir, settings)
        except Exception as exc:  # noqa: BLE001
            log.error("jobs_poller: %s", exc)
        await asyncio.sleep(15)


@app.on_event("startup")
async def _startup_recover_and_poll() -> None:
    # 1) Recuperación de huérfanos: el worker es subprocess de uvicorn y muere
    #    con el cgroup en un restart → meetings en pending/processing nunca
    #    terminarían solos. Al arrancar, ninguno puede estar vivo: a error.
    settings = get_settings()
    try:
        n = db.mark_orphans_error(settings.data_dir, "Interrumpida: el servicio se reinició durante el join/grabación")
        if n:
            log.info("startup: %s meeting(s) huérfano(s) marcados como error", n)
    except Exception as exc:  # noqa: BLE001
        log.error("startup: recuperación de huérfanos: %s", exc)
    # 2) Consumidor de jobs grabados.
    asyncio.create_task(_jobs_poller())


@app.get("/login")
def login_page(request: Request):
    if _valid_session(request):
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "login.html")

@app.post("/login")
def login(username: str = Form(...), password: str = Form(...)):
    settings = get_settings()
    if username != settings.admin_user or not check_password(password, settings.data_dir):
        return RedirectResponse("/login?error=1", status_code=303)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(COOKIE_NAME, _make_cookie(settings.data_dir), httponly=True, samesite="lax", max_age=COOKIE_MAX_AGE)
    return resp

@app.post("/logout", dependencies=[Depends(require_session)])
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE_NAME)
    return resp

@app.get("/")
def index(request: Request):
    if not _valid_session(request):
        return RedirectResponse("/login", status_code=303)
    return FileResponse(STATIC_DIR / "index.html")

@app.get("/healthz")
def healthz():
    return {"status": "ok"}

@app.get("/config", dependencies=[Depends(require_session)])
def get_config():
    return {"values": config_loader.load_effective()}

@app.put("/config", dependencies=[Depends(require_session)])
def put_config(body: dict):
    values = body.get("values") if isinstance(body, dict) and isinstance(body.get("values"), dict) else body
    if not isinstance(values, dict) or not values:
        raise HTTPException(400, {"error": "se requiere un objeto 'values' no vacío"})
    s = get_settings()
    try:
        coerced, errors = config_loader.save_overrides(values, s.data_dir)
    except Exception as exc:  # noqa: BLE001
        log.error("save_overrides fallo (ruta=%s, cwd=%s, DATA_DIR=%r): %s", s.data_dir / "bender.db", os.getcwd(), os.getenv("DATA_DIR"), exc)
        return JSONResponse({"error": "data_dir_unwritable", "message": f"No se puede escribir en el directorio de datos: {exc}"}, status_code=500)
    if errors:
        return JSONResponse({"error": "invalid_config", "errors": errors}, status_code=400)
    return {"status": "ok", "saved": sorted(coerced)}

@app.delete("/config/{key}", dependencies=[Depends(require_session)])
def delete_config(key: str):
    from .config_schema import FIELDS_BY_KEY
    if key not in FIELDS_BY_KEY: raise HTTPException(404, {"error": "unknown key"})
    s = get_settings()
    import sqlite3 as _s
    storage_key = "admin_password_hash" if key == "ADMIN_PASSWORD" else key
    try:
        with _s.connect(db_path(s.data_dir)) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("DELETE FROM settings WHERE key = ?", (storage_key,))
    except Exception as exc:  # noqa: BLE001
        log.error("delete_config fallo (ruta=%s, cwd=%s, DATA_DIR=%r): %s", db_path(s.data_dir), os.getcwd(), os.getenv("DATA_DIR"), exc)
        return JSONResponse({"error": "data_dir_unwritable", "message": f"No se puede escribir en el directorio de datos: {exc}"}, status_code=500)
    return {"status": "ok", "deleted": key}

def _public_settings() -> dict:
    s = get_settings()
    return {"admin_user": s.admin_user, "whisper_url": s.whisper_url, "whisper_model": s.whisper_model, "whisper_api_key_set": bool(s.whisper_api_key), "whisper_language": s.whisper_language, "llm_base_url": s.llm_base_url, "llm_model": s.llm_model, "llm_api_key_set": bool(s.llm_api_key), "bot_display_name": s.bot_display_name, "meet_enabled": s.meet_enabled, "teams_enabled": s.teams_enabled, "default_provider": s.default_provider, "audio_retention_days": s.audio_retention_days, "tz": s.tz, "data_dir": str(s.data_dir), "port": s.port, "avatar_url": "/api/avatar"}

@app.get("/api/settings", dependencies=[Depends(require_session)])
def get_settings_api():
    return _public_settings()

@app.get("/api/mcp-info", dependencies=[Depends(require_session)])
def mcp_info():
    s = get_settings()
    url = f"http://{s.mcp_host}:{s.mcp_port}/mcp"
    return {"transport": s.mcp_transport, "port": s.mcp_port, "url": url if s.mcp_transport == "http" else None, "token": s.mcp_auth_token or None, "token_set": bool(s.mcp_auth_token), "stdio_command": "bender-mcp", "stdio_args": [], "env": {"MCP_SERVER_TRANSPORT": s.mcp_transport, "MCP_PORT": str(s.mcp_port), "DATA_DIR": str(s.data_dir)}}

@app.put("/api/settings", dependencies=[Depends(require_session)])
def put_settings_api(body: dict):
    s = get_settings()
    allowed_str = {"whisper_url": 512, "whisper_model": 128, "whisper_language": 16, "llm_base_url": 512, "llm_model": 128, "tz": 64, "bot_display_name": 64}
    updates: dict[str, str] = {}
    for key, maxlen in allowed_str.items():
        if key in body and body[key] is not None:
            v = str(body[key]).strip()
            if not v or len(v) > maxlen: raise HTTPException(400, {"error": f"invalid {key}"})
            updates[key] = v
    for key in ("whisper_api_key", "llm_api_key"):
        if body.get(key): updates[key] = str(body[key]).strip()[:512]
    for key in ("meet_enabled", "teams_enabled"):
        if key in body:
            if not isinstance(body[key], bool): raise HTTPException(400, {"error": f"invalid {key}"})
            updates[key] = "true" if body[key] else "false"
    if "default_provider" in body:
        if body["default_provider"] not in {"meet", "teams"}: raise HTTPException(400, {"error": "invalid default_provider"})
        updates["default_provider"] = body["default_provider"]
    if "audio_retention_days" in body:
        try: d = int(body["audio_retention_days"])
        except (TypeError, ValueError): raise HTTPException(400, {"error": "invalid audio_retention_days"})
        if d < 1: raise HTTPException(400, {"error": "invalid audio_retention_days"})
        updates["audio_retention_days"] = str(d)
    if updates: db.set_settings(s.data_dir, {k.upper(): v for k, v in updates.items()})
    return _public_settings()

@app.post("/api/password", dependencies=[Depends(require_session)])
def change_password(body: dict):
    s = get_settings(); cur, new = body.get("current_password"), body.get("new_password")
    if not isinstance(cur, str) or not isinstance(new, str) or len(new) < s.min_password_length: raise HTTPException(400, {"error": "invalid_password"})
    if not check_password(cur, s.data_dir): raise HTTPException(401, {"error": "unauthorized"})
    db.set_setting(s.data_dir, "admin_password_hash", password_hash(new)); return {"status": "ok"}

@app.get("/api/avatar", dependencies=[Depends(require_session)])
def get_avatar():
    s = get_settings()
    for cand in [s.data_dir / "avatar.png", s.data_dir / "avatar.jpg", s.data_dir / "avatar.webp", s.data_dir / "avatar.gif"]:
        if cand.exists(): return FileResponse(cand, media_type="image/png" if cand.suffix == ".png" else f"image/{cand.suffix[1:]}")
    default = STATIC_DIR / "avatar.png"
    if default.exists(): return FileResponse(default, media_type="image/png")
    return JSONResponse({"error": "not_found"}, status_code=404)

@app.post("/api/avatar", dependencies=[Depends(require_session)])
async def upload_avatar(file: UploadFile = File(...)):
    s = get_settings()
    if file.content_type not in {"image/png", "image/jpeg", "image/webp", "image/gif"}: raise HTTPException(400, {"error": "invalid_image_type"})
    data = await file.read()
    if not data or len(data) > s.max_avatar_bytes: raise HTTPException(400, {"error": "invalid_image_size"})
    ext = ".png" if file.content_type == "image/png" else ".jpg" if file.content_type == "image/jpeg" else file.content_type.split("/")[-1]
    if ext not in {".png", ".jpg", ".webp", ".gif"}: ext = ".png"
    for old in ("avatar.png", "avatar.jpg", "avatar.webp", "avatar.gif"):
        try: (s.data_dir / old).unlink(missing_ok=True)
        except OSError: pass
    (s.data_dir / f"avatar{ext}").write_bytes(data); return {"status": "ok", "avatar_url": "/api/avatar"}

def _serialize(row: dict) -> dict:
    dur = None
    try:
        if row.get("started_at") and row.get("ended_at"): dur = int((datetime.fromisoformat(row["ended_at"]) - datetime.fromisoformat(row["started_at"])).total_seconds())
    except Exception: pass
    return {"id": row["id"], "title": row["title"], "provider": row["provider"], "url": row["url"], "status": row["status"], "started_at": row["started_at"], "ended_at": row["ended_at"], "created_at": row["created_at"], "updated_at": row["updated_at"], "duration_seconds": dur, "error_message": row.get("error_message")}

@app.get("/api/meetings", dependencies=[Depends(require_session)])
def list_meetings_api(): return {"meetings": [_serialize(r) for r in db.list_meetings(get_settings().data_dir)]}

@app.get("/api/meetings/{meeting_id}", dependencies=[Depends(require_session)])
def get_meeting_api(meeting_id: int):
    row = db.get_meeting(get_settings().data_dir, meeting_id)
    if not row: raise HTTPException(404, {"error": "not_found"})
    try: summary = json.loads(row["summary"]) if row.get("summary") else None
    except Exception: summary = None
    return {**_serialize(row), "bot_display_name": row.get("bot_display_name"), "transcript_text": row.get("transcript_text"), "summary": summary, "language": row.get("language")}

@app.get("/api/meetings/{meeting_id}/transcript", dependencies=[Depends(require_session)])
def get_transcript(meeting_id: int):
    row = db.get_meeting(get_settings().data_dir, meeting_id)
    if not row: raise HTTPException(404, {"error": "not_found"})
    if not row.get("transcript_text"): raise HTTPException(409, {"error": "not_ready"})
    return {"id": meeting_id, "transcript": row["transcript_text"]}

@app.get("/api/meetings/{meeting_id}/transcript/download", dependencies=[Depends(require_session)])
def download_transcript(meeting_id: int):
    row = db.get_meeting(get_settings().data_dir, meeting_id)
    if not row: raise HTTPException(404, {"error": "not_found"})
    if not row.get("transcript_text"): raise HTTPException(409, {"error": "not_ready"})
    return PlainTextResponse(row["transcript_text"], media_type="text/plain", headers={"Content-Disposition": f'attachment; filename="transcripcion-{meeting_id}.txt"'})

@app.get("/api/meetings/{meeting_id}/summary", dependencies=[Depends(require_session)])
def get_summary(meeting_id: int):
    row = db.get_meeting(get_settings().data_dir, meeting_id)
    if not row: raise HTTPException(404, {"error": "not_found"})
    try: return {"id": meeting_id, "summary": json.loads(row["summary"])}
    except Exception: raise HTTPException(409, {"error": "not_ready"})

@app.post("/api/jobs", dependencies=[Depends(require_session)])
async def create_job(body: dict):
    url = body.get("url") if isinstance(body, dict) else None
    if not isinstance(url, str) or not url.strip():
        log.info(json.dumps({"event": "join_error", "reason": "empty_url"}))
        return JSONResponse({"error": "invalid_request", "message": "Falta el enlace de la reunión."}, status_code=400)
    if not is_valid_meeting_url(url.strip()):
        log.info(json.dumps({"event": "join_error", "reason": "invalid_url", "url": url.strip()[:200]}))
        return JSONResponse({"error": "invalid_url", "message": "El enlace no parece una reunión de Google Meet ni de Microsoft Teams. Pega el enlace completo, por ejemplo https://meet.google.com/abc-defg-hij."}, status_code=400)
    s = get_settings()
    provider = detect_provider(url.strip())
    if (provider == "meet" and not s.meet_enabled) or (provider == "teams" and not s.teams_enabled):
        return JSONResponse({"error": "provider_disabled", "message": f"El proveedor {provider} está desactivado en la configuración."}, status_code=400)
    meeting_id = db.insert_pending(s.data_dir, provider, url.strip(), s.bot_display_name)
    log.info(json.dumps({"event": "join_started", "meeting_id": meeting_id, "provider": provider}))
    async def _run(mid: int, u: str):
        # Xvfb :99 persistente → workers con DISPLAY → browser HEADED en
        # display virtual. El bot-check de Meet rechazaba al invitado
        # anónimo headless ("En preparación…" → "No puedes unirte a esta
        # videollamada"; CDP en vivo reunión 33). Headed = menos señal de bot.
        import subprocess as _sp
        env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY") or ":99"}
        if not os.environ.get("DISPLAY"):
            try:
                _sp.run(["pgrep", "-f", "Xvfb :99"], capture_output=True, check=True)
            except Exception:
                _sp.Popen(["Xvfb", ":99", "-screen", "0", "1920x1080x24"], stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
                await asyncio.sleep(1.5)
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "app.worker", str(mid), u, stdout=asyncio.subprocess.PIPE, env=env)
        _processes[mid] = proc
        # El worker permanece en la reunión hasta max_meeting_minutes (o hasta
        # que la llamada termine); el seguimiento no debe cortarlo antes.
        wait_s = max(300, s.max_meeting_minutes * 60 + 600)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=wait_s)
        _processes.pop(mid, None)
        if out: log.info(out.decode(errors="replace")[:2000])
    asyncio.create_task(_run(meeting_id, url.strip())); return JSONResponse({"id": meeting_id, "status": "pending"}, status_code=202)

@app.post("/api/jobs/{meeting_id}/stop", dependencies=[Depends(require_session)])
async def stop_job(meeting_id: int):
    s = get_settings()
    if not db.get_meeting(s.data_dir, meeting_id): raise HTTPException(404, {"error": "not_found"})
    proc = _processes.get(meeting_id)
    if proc:
        try: proc.terminate()
        except Exception: pass
    db.update_meeting(s.data_dir, meeting_id, status="error", error_message="Detenida por el usuario"); return {"status": "stopped"}

@app.post("/api/meetings/{meeting_id}/process", dependencies=[Depends(require_session)])
@app.post("/api/meetings/{meeting_id}/retry", dependencies=[Depends(require_session)])
def process_meeting(meeting_id: int):
    settings = get_settings(); db.init_db(settings.data_dir)
    try: return pipeline.process_meeting(meeting_id, settings)
    except LookupError: raise HTTPException(404, {"error": "not_found"})
    except Exception as exc: return JSONResponse({"id": meeting_id, "status": "error", "error": str(exc)}, status_code=409)

@app.post("/api/cleanup", dependencies=[Depends(require_session)])
def cleanup():
    try: return pipeline.cleanup_old_audio()
    except Exception as exc: return JSONResponse({"error": str(exc)}, status_code=500)

@app.get("/api/meetings/{meeting_id}/job", dependencies=[Depends(require_session)])
def get_job(meeting_id: int):
    job = db.get_job(get_settings().data_dir, meeting_id)
    if job is None: raise HTTPException(404, {"error": "not_found"})
    return job

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
