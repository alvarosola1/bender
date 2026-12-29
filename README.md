# Bender

Bot que entra en reuniones de Google Meet y Microsoft Teams por enlace, escucha
únicamente (sin cámara ni micrófono), graba el audio, lo transcribe con un
servidor Whisper remoto y genera un resumen con un LLM. Guarda el histórico en
SQLite y lo expone por una web de administración y por MCP.

## Requisitos

- Docker con `docker compose` v2 (para despliegue directo) o
- Proxmox (para el helper `scripts/bender-pct.sh`, que crea un LXC Ubuntu 24.04
  con Bender **nativo** —venv + systemd, sin Docker dentro del contenedor).
- Un servidor Whisper compatible con la API de OpenAI
  (`POST /v1/audio/transcriptions`) y un LLM compatible con OpenAI
  (`POST /v1/chat/completions`), accesibles desde el contenedor.

## Quickstart (Docker)

```bash
git clone https://github.com/alvarosola1/bender.git
cd bender
cp .env.example .env   # rellena ADMIN_PASSWORD, WHISPER_*, LLM_*, MCP_AUTH_TOKEN
docker compose up -d --build
curl http://localhost:8000/healthz
```

La web está en `http://<host>:8000`. Los datos se guardan en `./data`
(volumen montado en `/data` dentro del contenedor).

## Arranque local (sin Docker)

Requiere Python ≥ 3.11. Solo sirve para pruebas; en producción usa Docker.
En Debian/Ubuntu puede hacer falta instalar el paquete `python3-venv` primero
(`sudo apt install python3-venv`).

```bash
git clone https://github.com/alvarosola1/bender.git
cd bender
python3 -m venv .venv
.venv/bin/python -m pip install -e . pytest httpx
cp .env.example .env   # rellena ADMIN_PASSWORD, WHISPER_* y LLM_*
# Carga las variables de .env y arranca en una terminal:
set -a; . ./.env; set +a
DATA_DIR=./data .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Luego abre `http://127.0.0.1:8000` y entra con `ADMIN_USER`/`ADMIN_PASSWORD`.
Para ejecutar las pruebas: `make test` (equivale a `.venv/bin/python -m pytest -q`).

## Proxmox (helper)

Seguir el patrón de los *helper scripts* de la comunidad: el script se lanza en
la **consola del host Proxmox** como `root`, crea el LXC con `pct create`, monta
el directorio de datos del host dentro del contenedor (bind mount `mp0`) y
ejecuta el instalador dentro del CT vía `pct exec`. Bender corre **nativo**
(venv de Python 3.12 + unidades systemd `bender.service` y
`bender-mcp.service`); no hay Docker dentro del LXC.

```bash
git clone https://github.com/alvarosola1/bender.git
cd bender
./scripts/bender-pct.sh create   # crea el CT y despliega Bender (todo en uno)
./scripts/bender-pct.sh recreate # recrea el CT (conserva datos) y despliega; -y salta la confirmación
./scripts/bender-pct.sh status   # estado del CT, servicios y healthz
./scripts/bender-pct.sh logs     # journal de Bender
./scripts/bender-pct.sh restart
./scripts/bender-pct.sh update   # git pull + reinstall + reinicio
./scripts/bender-pct.sh backup   # tar de los datos del host
./scripts/bender-pct.sh stop
./scripts/bender-pct.sh destroy  # borra el CT (los datos se conservan)
```

Por defecto crea el CT 120 (`bender`, Ubuntu 24.04, 2 vCPU, 3 GiB RAM, 8 GiB
disco en `local-lvm`, DHCP en `vmbr0`, `onboot=1`, unprivileged). Los datos
(SQLite y audio) viven en `/opt/bender-data` del host, montado en
`/opt/bender/data` del CT: sobreviven a `destroy` y a recreaciones del CT.

Si el repo es privado, exporta `BENDER_GIT_TOKEN` antes de ejecutar el script
(usa `BENDER_REPO_URL` para un fork). Se puede cambiar todo con variables de
entorno: `BENDER_CTID`, `BENDER_HOSTNAME`, `BENDER_STORAGE`, `BENDER_TEMPLATE`,
`BENDER_CORES`, `BENDER_MEMORY`, `BENDER_SWAP`, `BENDER_DISK_GB`,
`BENDER_BRIDGE`, `BENDER_DATA_DIR`. Para usar un `.env` propio en lugar del
generado: `./scripts/bender-pct.sh deploy --env ./mi.env`.

Al terminar el script imprime las URLs (web `:8000`, MCP `:8001`) y la IP del
CT; la contraseña de admin y el token MCP quedan en `/opt/bender/.env` dentro
del CT.

## Variables de entorno

| Variable | Obligatoria | Defecto | Descripción |
|---|---|---|---|
| `ADMIN_USER` | Sí | `admin` | Usuario de la web |
| `ADMIN_PASSWORD` | Sí | — | Contraseña de la web |
| `WHISPER_URL` | Sí | — | Base del servidor Whisper (sin `/v1/...`) |
| `WHISPER_MODEL` | Sí | — | Modelo Whisper |
| `WHISPER_API_KEY` | No | vacío | Clave Whisper |
| `WHISPER_LANGUAGE` | No | `auto` | Idioma forzado o `auto` |
| `LLM_BASE_URL` | Sí | — | Base OpenAI-compatible |
| `LLM_MODEL` | Sí | — | Modelo LLM |
| `LLM_API_KEY` | Sí | — | Clave LLM |
| `BOT_DISPLAY_NAME` | No | `Bender` | Nombre con el que entra el bot |
| `BOT_AVATAR_PATH` | No | avatar incluido | Ruta al avatar por defecto |
| `DATA_DIR` | No | `/data` | Directorio de datos (SQLite y audio) |
| `AUDIO_RETENTION_DAYS` | No | `7` | Días de retención del audio |
| `PORT` | No | `8000` | Puerto de la web |
| `MCP_SERVER_TRANSPORT` | No | `http` en el compose | `stdio` o `http` |
| `MCP_PORT` | No | `8001` | Puerto MCP HTTP |
| `MCP_AUTH_TOKEN` | No | — | Token Bearer del MCP HTTP |
| `TZ` | No | `Europe/Madrid` | Zona horaria |

## Uso

- **Web:** login con `ADMIN_USER`/`ADMIN_PASSWORD`. Permite ver el histórico,
  lanzar reuniones por enlace, cambiar ajustes y subir un avatar.
- **MCP (stdio):** `bender-mcp` con `MCP_SERVER_TRANSPORT=stdio` y
  `DATA_DIR` apuntando a los datos. Herramientas: `list_meetings`,
  `get_meeting`, `get_meeting_transcript`, `search_meetings`,
  `ask_about_meetings`.
- **MCP (HTTP):** `http://<host>:8001/mcp` con cabecera
  `Authorization: Bearer <MCP_AUTH_TOKEN>` (streamable HTTP).

## Retención de datos

El audio se borra tras `AUDIO_RETENTION_DAYS` días (por defecto 7);
transcripciones y resúmenes se conservan indefinidamente. La limpieza se
puede solicitar con `POST /api/cleanup`.

## Troubleshooting

- `curl http://localhost:8000/healthz` no responde: con Docker revisa
  `docker compose ps` y `docker compose logs`; en Proxmox, `./scripts/bender-pct.sh
  status` y `./scripts/bender-pct.sh logs` (journal de `bender.service`).
- El bot no entra: comprueba que `MEET_ENABLED`/`TEAMS_ENABLED` están
  activos y que la sesión del navegador no haya caducado.
- Error de Whisper/LLM: verifica `WHISPER_URL`, `LLM_BASE_URL` y claves
  desde dentro del contenedor.

Ver también `docs/ARCHITECTURE.md`, `docs/CONTRACTS.md` y
`docs/TESTING.md`. El flujo de unión y cómo probarlo está en
`docs/join.md`.
