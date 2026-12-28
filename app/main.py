"""Entradas HTTP mínimas del pipeline (t_8f5045b0).

La API completa (login, histórico, MCP) la añade otra tarea; aquí solo
existen /healthz y los endpoints de pipeline, sin autenticación, para uso interno.
"""
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from . import db, pipeline
from .config import get_settings

app = FastAPI(title="Bender")


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/api/meetings/{meeting_id}/process")
@app.post("/api/meetings/{meeting_id}/retry")
def process_meeting(meeting_id: int):
    settings = get_settings()
    db.init_db(settings.data_dir)
    try:
        return pipeline.process_meeting(meeting_id, settings)
    except LookupError:
        raise HTTPException(404, {"error": "not_found"})
    except Exception as exc:
        return JSONResponse({"id": meeting_id, "status": "error", "error": str(exc)}, status_code=409)


@app.post("/api/cleanup")
def cleanup():
    try:
        return pipeline.cleanup_old_audio()
    except Exception as exc:
        raise HTTPException(500, {"error": str(exc)})


@app.get("/api/meetings/{meeting_id}/job")
def get_job(meeting_id: int):
    settings = get_settings()
    job = db.get_job(settings.data_dir, meeting_id)
    if job is None:
        raise HTTPException(404, {"error": "not_found"})
    return job
