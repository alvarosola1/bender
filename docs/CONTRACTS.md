# Bender — Contratos

## 1. Variables de entorno

| Variable | Tipo | Obligatoria | Valor por defecto | Descripción |
|---|---|---|---|---|
| `ADMIN_USER` | string | Sí | — | Usuario de la web |
| `ADMIN_PASSWORD` | string | Sí | — | Contraseña de la web |
| `WHISPER_URL` | URL | Sí | — | Base del servidor Whisper |
| `WHISPER_MODEL` | string | Sí | — | Modelo Whisper |
| `WHISPER_API_KEY` | string | No | (vacío) | Clave Whisper |
| `WHISPER_LANGUAGE` | string | No | `auto` | Idioma o auto |
| `LLM_BASE_URL` | URL | Sí | — | Base OpenAI-compatible |
| `LLM_MODEL` | string | Sí | — | Modelo LLM |
| `LLM_API_KEY` | string | Sí | — | Clave LLM |
| `BOT_DISPLAY_NAME` | string | No | `Bender` | Nombre del bot |
| `BOT_AVATAR_PATH` | ruta | No | (vacío) | Ruta avatar |
| `DATA_DIR` | ruta | No | `/data` | Directorio de datos |
| `AUDIO_RETENTION_DAYS` | entero | No | `7` | Días de retención de audio |
| `MEET_ENABLED` | booleano | No | `true` | Meet activado |
| `TEAMS_ENABLED` | booleano | No | `true` | Teams activado |
| `PORT` | entero | No | `8000` | Puerto HTTP |
| `TZ` | string | No | `Europe/Madrid` | Zona horaria |
| `MAX_MEETING_MINUTES` | entero | No | `240` | Duración máxima |
| `MCP_SERVER_TRANSPORT` | string | No | `stdio` | `stdio` o `http` |
| `MCP_PORT` | entero | No | `8001` | Puerto MCP HTTP |
| `MCP_AUTH_TOKEN` | string | No | (vacío) | Token MCP HTTP |

## 2. Esquema SQL

SQLite en `${DATA_DIR}/bender.db`. Tabla `meetings` con `id`, `title`, `provider` (`meet`/`teams`), `url`, `status` (`pending`/`processing`/`done`/`error`), `started_at`, `ended_at`, `bot_display_name`, `audio_path`, `transcript_path`, `transcript_text`, `summary`, `language`, `error_message`, `created_at`, `updated_at`. Tabla adicional `meetings_fts` (FTS5) para búsqueda.

## 3. API HTTP

Base `http://<host>:<PORT>`. Login por cookie firmada; `/api/*` requiere sesión (401 si no). Endpoints: `GET/POST /login`, `POST /logout`, `GET /healthz`, `GET/PUT /api/settings`, `POST /api/password`, `GET/POST /api/avatar`, `GET /api/meetings`, `GET /api/meetings/{id}`, `GET /api/meetings/{id}/transcript`, `GET /api/meetings/{id}/transcript/download`, `GET /api/meetings/{id}/summary`, `POST /api/jobs`, `POST /api/jobs/{id}/stop`, `POST /api/meetings/{id}/process`, `POST /api/meetings/{id}/retry`, `POST /api/cleanup`, `GET /api/meetings/{id}/job`, `GET /api/mcp-info`.

## 4. Formato del resumen

`{"title": string, "participants": [string], "key_points": [string], "decisions": [string], "action_items": [{"text": string, "assignee": string|null}]}`

## 5. MCP

- Transporte stdio mediante `bender-mcp` (por defecto) y streamable HTTP en `POST /mcp` (puerto `MCP_PORT`, por defecto 8001). Token opcional `MCP_AUTH_TOKEN` (`Authorization: Bearer`).
- Herramientas (solo lectura): `list_meetings(limit, from_date, to_date, provider, query)`, `get_meeting(id)`, `get_meeting_transcript(id)`, `search_meetings(query, limit)` con FTS5 sin acentos sobre título, resumen y transcripción, y `ask_about_meetings(question, provider)`.
- Recursos: `bender://meetings/recent` y `bender://meetings/{id}`.

## 6. Ejemplo de `.env`

```dotenv
ADMIN_USER=admin
ADMIN_PASSWORD=cambiar-esto
WHISPER_URL=http://whisper:8080
WHISPER_MODEL=small
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
LLM_API_KEY=sk-...
DATA_DIR=/data
PORT=8000
MCP_SERVER_TRANSPORT=stdio
MCP_PORT=8001
MCP_AUTH_TOKEN=
```
