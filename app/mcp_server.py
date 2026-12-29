"""Servidor MCP de Bender: histórico de reuniones (solo lectura).

Transporte stdio (por defecto) o streamable HTTP.
Variables: DATA_DIR, MCP_SERVER_TRANSPORT (stdio|http), MCP_PORT, MCP_AUTH_TOKEN.
"""
import argparse
import json
import os
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from .paths import resolve_data_dir


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()

def _data_dir() -> Path:
    return resolve_data_dir()

def _connect_ro() -> sqlite3.Connection:
    path = _data_dir() / "bender.db"
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn

def _parse_summary(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None

def _public(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "title": row["title"], "provider": row["provider"], "status": row["status"], "started_at": row["started_at"], "ended_at": row["ended_at"], "created_at": row["created_at"], "updated_at": row["updated_at"]}

def _search_rows(query: str, limit: int) -> list[dict]:
    q = _normalize(query).strip()
    if not q:
        return []
    try:
        with _connect_ro() as conn:
            tokens = [t for t in q.replace("'", "").split() if t]
            if not tokens:
                return []
            match_expr = " OR ".join(f'"{t}"' for t in tokens)
            rows = conn.execute("SELECT m.* FROM meetings_fts f JOIN meetings m ON m.id = f.id WHERE meetings_fts MATCH ? ORDER BY m.created_at DESC LIMIT ?", (match_expr, limit)).fetchall()
            return [_public(r) for r in rows]
    except Exception:
        pass
    try:
        with _connect_ro() as conn:
            rows = conn.execute("SELECT * FROM meetings ORDER BY created_at DESC").fetchall()
    except Exception:
        return []
    out = []
    for r in rows:
        haystack = _normalize(f"{r['title'] or ''} {r['summary'] or ''} {r['transcript_text'] or ''}")
        if q in haystack or any(t in haystack for t in q.split()):
            out.append(_public(r))
            if len(out) >= limit:
                break
    return out

mcp = FastMCP("bender", host="0.0.0.0", port=int(os.getenv("MCP_PORT", "8001")))

@mcp.tool()
def list_meetings(limit: int = 20, from_date: str | None = None, to_date: str | None = None, provider: str | None = None, query: str | None = None) -> list[dict]:
    """Lista reuniones recientes (solo lectura). limit 1-100 por defecto 20. from_date/to_date ISO opcionales. provider 'meet' o 'teams'. query opcional sin acentos."""
    limit = max(1, min(limit, 100))
    if query:
        rows = _search_rows(query, limit)
        return [r for r in rows if not provider or r["provider"] == provider]
    try:
        with _connect_ro() as conn:
            sql = "SELECT * FROM meetings WHERE 1=1"; params: list[Any] = []
            if from_date: sql += " AND created_at >= ?"; params.append(from_date)
            if to_date: sql += " AND created_at <= ?"; params.append(to_date)
            if provider in ("meet", "teams"): sql += " AND provider = ?"; params.append(provider)
            sql += " ORDER BY created_at DESC LIMIT ?"; params.append(limit)
            return [_public(r) for r in conn.execute(sql, params).fetchall()]
    except Exception:
        return []

@mcp.tool()
def get_meeting(id: int) -> dict:
    """Devuelve metadatos y resumen completo de una reunión por id (solo lectura)."""
    try:
        with _connect_ro() as conn:
            row = conn.execute("SELECT * FROM meetings WHERE id = ?", (id,)).fetchone()
    except Exception as exc:
        return {"error": str(exc)}
    if not row: return {"error": "not_found", "id": id}
    data = _public(row); data.update({"bot_display_name": row["bot_display_name"], "summary": _parse_summary(row["summary"]), "language": row["language"], "error_message": row["error_message"]}); return data

@mcp.tool()
def get_meeting_transcript(id: int) -> dict:
    """Devuelve la transcripción completa de una reunión por id (solo lectura)."""
    try:
        with _connect_ro() as conn:
            row = conn.execute("SELECT transcript_text FROM meetings WHERE id = ?", (id,)).fetchone()
    except Exception as exc:
        return {"error": str(exc)}
    if not row: return {"error": "not_found", "id": id}
    if not row["transcript_text"]: return {"error": "not_ready", "id": id}
    return {"id": id, "transcript": row["transcript_text"]}

@mcp.tool()
def search_meetings(query: str, limit: int = 20) -> list[dict]:
    """Busca reuniones por texto en título, resumen y transcripción (FTS, sin acentos)."""
    return _search_rows(query, max(1, min(limit, 100)))

@mcp.tool()
def ask_about_meetings(question: str, provider: str | None = None) -> dict:
    """Responde preguntas sobre reuniones pasadas usando el histórico. Recupera reuniones relevantes y, si el LLM está configurado, genera una respuesta; si no, devuelve el contexto."""
    rows = _search_rows(question, 5)
    if provider: rows = [r for r in rows if r["provider"] == provider]
    if not rows:
        stop = {"que", "cual", "cuando", "donde", "quien", "sobre", "fue", "hay", "the", "what", "when"}
        for w in [w for w in _normalize(question).split() if w not in stop]:
            rows = _search_rows(w, 5)
            if rows: break
    if not rows: return {"answer": "No he encontrado reuniones relevantes en el histórico.", "context": []}
    context = []
    try:
        with _connect_ro() as conn:
            for r in rows:
                full = conn.execute("SELECT title, summary, transcript_text FROM meetings WHERE id = ?", (r["id"],)).fetchone()
                if full: context.append({"id": r["id"], "title": full["title"], "summary": _parse_summary(full["summary"]), "transcript_excerpt": (full["transcript_text"] or "")[:2000]})
    except Exception: pass
    try:
        import httpx
        base = os.getenv("LLM_BASE_URL", "").rstrip("/"); model = os.getenv("LLM_MODEL", ""); key = os.getenv("LLM_API_KEY", "")
        if base and model and key:
            resp = httpx.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, json={"model": model, "temperature": 0.2, "max_tokens": 512, "messages": [{"role": "system", "content": "Responde solo con la información de las reuniones dadas. Si no está, dilo."}, {"role": "user", "content": f"Pregunta: {question}\n\nContexto:\n{json.dumps(context, ensure_ascii=False)}"}]}, timeout=30)
            resp.raise_for_status(); return {"answer": resp.json()["choices"][0]["message"]["content"], "context": context}
    except Exception: pass
    return {"answer": None, "context": context, "hint": "LLM no disponible; usa el contexto para responder."}

@mcp.resource("bender://meetings/recent")
def recent_meetings() -> str:
    """Lista JSON de las reuniones más recientes (hasta 20)."""
    return json.dumps({"meetings": list_meetings(limit=20)}, ensure_ascii=False, default=str)

@mcp.resource("bender://meetings/{id}")
def meeting_detail(id: int) -> str:
    """Detalle (metadatos y resumen) de una reunión por id."""
    return json.dumps(get_meeting(id), ensure_ascii=False, default=str)


def _http_app():
    """App Starlette del transporte streamable-HTTP, compatible entre versiones.

    El SDK ``mcp`` renombró/movió el método entre versiones (``http_app`` en
    versiones antiguas, ``streamable_http_app`` en las actuales); se prueba
    ambos para no depender de una versión concreta.
    """
    for name in ("http_app", "streamable_http_app"):
        fn = getattr(mcp, name, None)
        if callable(fn):
            try:
                return fn()
            except TypeError:
                return fn(path="/mcp")
    raise RuntimeError("el SDK mcp instalado no expone app HTTP (se requiere mcp>=1.8)")


def main() -> None:
    import uvicorn
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse
    parser = argparse.ArgumentParser(); parser.add_argument("--transport", choices=["stdio", "http"], default=None); parser.add_argument("--port", type=int, default=None); args = parser.parse_args()
    transport = args.transport or os.getenv("MCP_SERVER_TRANSPORT", "stdio")
    if args.port: os.environ["MCP_PORT"] = str(args.port)
    if transport == "http":
        token = os.getenv("MCP_AUTH_TOKEN", "")
        if token:
            class _Auth(BaseHTTPMiddleware):
                async def dispatch(self, request, call_next):
                    if request.url.path == "/healthz": return await call_next(request)
                    if request.headers.get("authorization") != f"Bearer {token}": return JSONResponse({"error": "unauthorized"}, status_code=401)
                    return await call_next(request)
            uvicorn.run(_Auth(_http_app()), host="0.0.0.0", port=int(os.getenv("MCP_PORT", "8001")))
        else:
            mcp.settings.port = int(os.getenv("MCP_PORT", "8001"))
            mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")

if __name__ == "__main__":
    main()
