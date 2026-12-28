# Bender — Contratos

> Este documento es cerrado. Las tareas hijas deben usar exactamente estos nombres, valores y rutas. Si un cambio es necesario, hay que actualizar este documento y abrir una nueva revisión.

## 1. Variables de entorno

Todas las variables se leen al arrancar. Cambiarlas exige reiniciar el contenedor.

| Variable | Tipo | Obligatoria | Valor por defecto | Descripción |
|---|---|---|---|---|
| `ADMIN_USER` | string | Sí | — | Nombre de usuario de la web de administración |
| `ADMIN_PASSWORD` | string | Sí | — | Contraseña de la web de administración |
| `WHISPER_URL` | URL | Sí | — | Base del servidor Whisper, sin barra final. Debe exponer `POST /v1/audio/transcriptions` |
| `WHISPER_MODEL` | string | Sí | — | Nombre del modelo Whisper (p. ej. `whisper-1`, `small`, `base`) |
| `WHISPER_API_KEY` | string | No | (vacío) | Clave de API del servidor Whisper. Si está vacía, no se envía cabecera de autorización |
| `WHISPER_LANGUAGE` | string | No | `auto` | Idioma ISO 639-1 a forzar (`es`, `en`, …) o `auto` para no enviar el parámetro |
| `LLM_BASE_URL` | URL | Sí | — | Base del endpoint compatible con OpenAI, sin barra final. Debe exponer `POST /chat/completions` |
| `LLM_MODEL` | string | Sí | — | Nombre del modelo LLM (p. ej. `gpt-4o-mini`, `qwen2.5`) |
| `LLM_API_KEY` | string | Sí | — | Clave de API del LLM |
| `BOT_DISPLAY_NAME` | string | No | `Bender` | Nombre con el que el bot entra como invitado |
| `BOT_AVATAR_PATH` | ruta | No | (vacío) | Ruta absoluta a una imagen de avatar. Si está vacía, el bot no usa avatar |
| `DATA_DIR` | ruta | No | `/data` | Directorio para la base de datos, sesiones y archivos temporales |
| `AUDIO_RETENTION_DAYS` | entero | No | `7` | Días que se conserva el audio antes de borrarse. Debe ser ≥ 1 |
| `MEET_ENABLED` | booleano | No | `true` | Si es `false`, los jobs de Meet devuelven 400 |
| `TEAMS_ENABLED` | booleano | No | `true` | Si es `false`, los jobs de Teams devuelven 400 |
| `PORT` | entero | No | `8000` | Puerto HTTP del servicio. Debe estar entre 1 y 65535 |
| `TZ` | string | No | `Europe/Madrid` | Zona horaria usada para los registros y la interfaz |
| `MAX_MEETING_MINUTES` | entero | No | `240` | Duración máxima permitida para un job, en minutos. Debe ser ≥ 1 |

Valores booleanos admitidos (sin distinción de mayúsculas): `true`, `false`, `1`, `0`, `yes`, `no`. Cualquier otro valor se considera error de arranque.

## 2. Esquema SQL

La base de datos es SQLite, en `${DATA_DIR}/bender.db`. Se crea automáticamente al arrancar si no existe.

```sql
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    provider TEXT NOT NULL CHECK (provider IN ('meet', 'teams')),
    url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'done', 'error')),
    started_at TEXT,
    ended_at TEXT,
    bot_display_name TEXT NOT NULL DEFAULT 'Bender',
    audio_path TEXT,
    transcript_path TEXT,
    transcript_text TEXT,
    summary TEXT,
    language TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_meetings_created_at ON meetings (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_meetings_status ON meetings (status);
```

- `id`: entero autoincremental. En la API se devuelve como número.
- `title`: título propuesto por el LLM o `NULL` si aún no hay resumen.
- `provider`: `meet` o `teams`. Se deduce de la URL: `meet.google.com` → `meet`; cualquier URL que contenga `teams.microsoft.com` o `teams.live.com` → `teams`. Cualquier otro dominio devuelve 400.
- `status`: `pending` (creado, sin procesar), `processing` (el worker está trabajando), `done` (transcripción y resumen generados) o `error`.
- `started_at` y `ended_at`: fechas ISO 8601 con zona horaria (`Europe/Madrid` por defecto). `NULL` si no se conoce.
- `audio_path`, `transcript_path` y `summary`: `NULL` hasta que se generen. El `summary` es el JSON descrito en la sección 4.3.
- `language`: código ISO 639-1 detectado o `NULL`.
- `created_at` y `updated_at`: fechas ISO 8601 obligatorias.

No hay otras tablas. La configuración de la web se lee de las variables de entorno; no se guarda en la base de datos.

## 3. API HTTP

Base: `http://<host>:<PORT>`. Todos los cuerpos de respuesta son JSON salvo que se indique lo contrario. Las fechas se devuelven en ISO 8601.

### 3.1 Autenticación y sesión

- `GET /login` — Muestra el formulario de inicio de sesión. Redirige a `/` si ya hay sesión válida.
- `POST /login` — Formulario con `username` y `password`. Si coinciden con `ADMIN_USER` y `ADMIN_PASSWORD`, crea una cookie de sesión firmada y redirige a `/`. Si no, muestra de nuevo el formulario con error.
- `POST /logout` — Borra la cookie de sesión y redirige a `/login`.

Toda la interfaz y todas las rutas `/api/*` exigen sesión válida. Sin sesión, las rutas `/api/*` devuelven `401 {"error": "unauthorized"}` y la interfaz redirige a `/login`.

### 3.2 Endpoints de la API

#### `GET /api/settings`

Devuelve la configuración pública actual. Nunca devuelve contraseñas ni claves.

```json
{
  "admin_user": "admin",
  "meet_enabled": true,
  "teams_enabled": true,
  "bot_display_name": "Bender",
  "audio_retention_days": 7,
  "whisper_model": "small",
  "llm_model": "gpt-4o-mini",
  "tz": "Europe/Madrid",
  "port": 8000
}
```

#### `PUT /api/settings`

Acepta únicamente los campos `bot_display_name` (string, 1-64 caracteres), `meet_enabled` (booleano) y `teams_enabled` (booleano). Las claves y contraseñas solo se cambian reiniciando el contenedor con nuevas variables de entorno. Devuelve `200` con la configuración actualizada o `400` si el cuerpo no es válido.

#### `GET /api/meetings`

Lista las reuniones ordenadas por `created_at` descendente. No se expone paginación en esta versión: se devuelven como máximo 100 reuniones.

```json
{
  "meetings": [
    {
      "id": 1,
      "title": null,
      "provider": "meet",
      "status": "pending",
      "started_at": null,
      "ended_at": null,
      "created_at": "2026-12-28T10:00:00+01:00",
      "updated_at": "2026-12-28T10:00:00+01:00"
    }
  ]
}
```

#### `GET /api/meetings/{id}`

Devuelve una reunión completa, sin `audio_path` ni `transcript_path`. Devuelve `404 {"error": "not_found"}` si no existe.

```json
{
  "id": 1,
  "title": "Reunión de equipo",
  "provider": "meet",
  "status": "done",
  "started_at": "2026-12-28T10:01:00+01:00",
  "ended_at": "2026-12-28T10:20:00+01:00",
  "bot_display_name": "Bender",
  "transcript_text": "Hola, bienvenidos...",
  "summary": {"title": "Reunión de equipo", "participants": [], "key_points": [], "decisions": [], "action_items": []},
  "language": "es",
  "error_message": null,
  "created_at": "2026-12-28T10:00:00+01:00",
  "updated_at": "2026-12-28T10:20:00+01:00"
}
```

#### `GET /api/meetings/{id}/transcript`

Devuelve `200 {"id": 1, "transcript": "..."}` si la reunión existe y tiene transcripción, `404` si no existe o `409 {"error": "not_ready"}` si aún no está lista.

#### `GET /api/meetings/{id}/summary`

Devuelve `200 {"id": 1, "summary": {...}}` si la reunión existe y tiene resumen, `404` si no existe o `409 {"error": "not_ready"}` si aún no está lista. El formato del resumen es el de la sección 4.3.

#### `POST /api/jobs`

Crea un job para unirse a una reunión. El cuerpo debe ser JSON:

```json
{"url": "https://meet.google.com/abc-defg-hij"}
```

- Si la URL es válida y el proveedor está activado, crea un registro `pending` y devuelve `202 {"id": 1, "status": "pending"}`.
- Si la URL no es válida o el proveedor está desactivado, devuelve `400 {"error": "invalid_url"}`.
- Si el cuerpo no es JSON o falta `url`, devuelve `400 {"error": "invalid_request"}`.

No se acepta ningún otro cuerpo. El job se ejecuta en segundo plano y no se puede cancelar por la API.

#### `GET /healthz`

Devuelve `200 {"status": "ok"}` sin necesidad de autenticación.

## 4. Formato del resumen

El campo `summary` de la API y la base de datos es un objeto JSON con esta forma exacta:

```json
{
  "title": "string",
  "participants": ["string"],
  "key_points": ["string"],
  "decisions": ["string"],
  "action_items": [{"text": "string", "assignee": null}]
}
```

- `title`: título breve propuesto por el LLM (máximo 120 caracteres).
- `participants`: lista de nombres detectados. Si no se detectan, lista vacía.
- `key_points`: puntos clave de la conversación.
- `decisions`: decisiones explícitas. Si no hay ninguna, lista vacía.
- `action_items`: lista de acciones. `assignee` es un nombre o `null`.

## 5. MCP

- Transporte Streamable HTTP en `GET` y `POST /mcp` (mismo puerto que la API).
- Punto de entrada `bender-mcp` para transporte stdio.
- Herramientas (todas de solo lectura):

| Herramienta | Parámetros | Descripción |
|---|---|---|
| `list_meetings` | ninguno | Lista hasta 20 reuniones con `id`, `title`, `provider` y `status` |
| `get_meeting` | `id: integer` | Devuelve los metadatos y el resumen de una reunión |
| `search_meetings` | `query: string` | Busca reuniones por título o transcripción |
| `ask_about_meetings` | `question: string` | Responde a una pregunta usando las transcripciones guardadas |

## 6. Ejemplo de `.env`

```dotenv
ADMIN_USER=admin
ADMIN_PASSWORD=cambiar-esto
WHISPER_URL=http://whisper:8080
WHISPER_MODEL=small
WHISPER_API_KEY=
WHISPER_LANGUAGE=auto
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
LLM_API_KEY=sk-...
BOT_DISPLAY_NAME=Bender
DATA_DIR=/data
AUDIO_RETENTION_DAYS=7
MEET_ENABLED=true
TEAMS_ENABLED=true
PORT=8000
TZ=Europe/Madrid
MAX_MEETING_MINUTES=240
```
