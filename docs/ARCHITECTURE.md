# Bender — Arquitectura

> Documento rector del proyecto. Las tareas hijas no deben contradecir las decisiones de esta versión sin actualizar primero este documento.

## 1. Qué es Bender

Bot que entra en reuniones de Google Meet y Microsoft Teams, escucha únicamente (sin cámara ni micrófono), graba solo el audio, lo transcribe con un servidor Whisper remoto, genera un resumen con un LLM configurable, guarda el histórico en SQLite y expone las reuniones por una API HTTP y por MCP.

## 2. Componentes

```text
                     ┌───────────────────────────────────────────────┐
                     │  LXC Bender (2 vCPU, 2 GiB RAM, ≤ 10 GiB)    │
  Usuario (web) ────►│  FastAPI (uvicorn, :8000)                     │
                     │    ├─ Web admin (login, settings, reuniones)  │
                     │    └─ API /api/* y MCP streamable HTTP /mcp   │
                     │         │  (lanzan job y consultan SQLite)    │
                     │         ▼                                     │
                     │  Worker (subproceso, un job por reunión)      │
                     │    ├─ Playwright + Chromium headless          │
                     │    └─ captura de audio del sink virtual       │
                     │         │                                     │
                     │  SQLite (DATA_DIR/bender.db) + audio/transcript│
                     └──────────┬────────────────────────────────────┘
                                │ HTTPS / HTTP
                    ┌───────────┴────────────┐   ┌───────────────────────┐
                    ▼                        ▼   ▼                       │
             Whisper remoto            LLM (compatible OpenAI)      Meet / Teams
             POST /v1/audio/           POST /chat/completions       (join headless)
             transcriptions            (base_url configurable)      │
```

- **Un solo contenedor, un solo servicio Python.** No hay Redis, ni cola externa, ni segundo proceso permanente. El worker se lanza como subproceso efímero por cada reunión y termina al acabar.
- **Stack:** Python 3.12+, FastAPI, Uvicorn, Playwright (Python), Chromium headless, `httpx`, `mcp` (SDK oficial Python), `pydantic`/`pydantic-settings`, `Jinja2` para las vistas mínimas de administración.
- **Sin dependencias de Node** en el runtime.

## 3. Flujo de una reunión

1. El usuario envía `POST /api/jobs` con la URL de Meet o Teams.
2. La web crea un registro `meetings` con `status=pending` y responde `202` con su `id`.
3. El worker valida el proveedor por el dominio de la URL y comprueba que `MEET_ENABLED`/`TEAMS_ENABLED` esté activo.
4. Abre Chromium headless con el perfil de sesión persistente del bot (ver §4), navega a la URL, acepta la entrada (lobby si lo hay) y entra con cámara y micrófono apagados.
5. Durante la llamada, el audio de la pestaña se captura desde el *sink* virtual del contenedor (ver §5) a 16 kHz mono y se guarda en un archivo temporal OGG/Opus.
6. Detección de fin: cierre de la pestaña, desaparición del indicador de llamada durante 30 s continuos o error de red persistente (3 reintentos sin éxito). No se reentran automáticamente reuniones abandonadas.
7. Al terminar, se convierte el audio a WAV PCM 16 kHz mono y se sube a Whisper en un único envío si la reunión dura ≤ 25 minutos; si es más larga, se divide en trozos de 25 minutos sin solape y se concatenan las transcripciones en orden. Se usa el idioma configurado en `WHISPER_LANGUAGE` (`auto` si no se fuerza).
8. Con la transcripción, se pide al LLM un resumen estructurado (ver §6). Si Whisper o el LLM fallan, el registro queda en `error`, se conserva lo que ya se haya obtenido y el audio se borra si la transcripción falló.
9. El audio se conserva `AUDIO_RETENTION_DAYS` días (por defecto 7) y luego se borra; la transcripción y el resumen se conservan indefinidamente.

## 4. Unión a reuniones: decisión

**Decisión: Playwright con Chromium headless, perfil de sesión persistente por proveedor, cuentas dedicadas al bot. Sin frameworks de terceros (Recall.ai, Vexa, etc.).**

- **Google Meet:** se intenta primero con la sesión guardada de una cuenta de Google dedicada al bot. Si no hay sesión, se entra como invitado con el nombre `BOT_DISPLAY_NAME` y se espera en el lobby hasta que un humano admita al bot (máximo 120 s). Google bloquea habitualmente los navegadores de invitados en servidores, por lo que el modo invitado es solo un respaldo.
- **Microsoft Teams:** se requiere la sesión guardada de una cuenta Microsoft dedicada. El modo invitado solo se usa si el enlace lo permite y no exige autenticación; si no, el job termina en `error`. No se usa la API de Microsoft Graph ni se requiere registro de aplicación Azure.
- **Sesiones:** se generan manualmente en un equipo con pantalla mediante un script de un solo uso y se guardan en `DATA_DIR/sessions/`. La sesión no se renueva automáticamente; si caduca, los jobs quedan en `error` y hay que regenerarla.
- **Límites de ToS:** automatizar cuentas de Google/Microsoft puede incumplir sus condiciones de uso si se usa una cuenta personal. Por eso se exige una cuenta dedicada y se avisa a quien despliega de que debe verificar las condiciones de su organización.
- **Reintentos:** máximo 2 reintentos del join (espera 5 s entre ellos). Si el bot ya está dentro, no se hace nada más.

## 5. Captura de audio

**Decisión: captura del sink virtual del sistema del contenedor, no de la pestaña.**

- El contenedor ejecuta un *null sink* de PipeWire/PulseAudio. Chromium se enruta a ese sink y `ffmpeg -f pulse -i <sink>.monitor` graba el audio en OGG/Opus a 16 kHz mono.
- El bot nunca usa micrófono ni cámara: se lanzan con `--use-fake-device-for-media-stream` y `--use-fake-ui-for-media-stream`, y la interfaz de la reunión se deja con ambos apagados.
- El audio temporal se convierte a WAV PCM 16 kHz mono antes de enviarlo a Whisper. El archivo OGG original se descarta tras la conversión.

Esto evita picos de CPU (la grabación es pasiva) y no depende de la API de `getUserMedia` del navegador.

## 6. Transcripción y resumen

- **Whisper:** API compatible con OpenAI en `POST {WHISPER_URL}/v1/audio/transcriptions` (multipart, campo `file`, `model`, `language`, `response_format=text`). Se acepta cualquier servidor que exponga ese endpoint (faster-whisper-server, whisper.cpp-server, OpenAI, etc.).
- **LLM:** cliente compatible con OpenAI, configurable por `LLM_BASE_URL`, `LLM_MODEL` y `LLM_API_KEY`. Se envía la transcripción completa y se pide una respuesta JSON con `title`, `participants` (lista), `key_points` (lista), `decisions` (lista) y `action_items` (lista de objetos con `text` y `assignee`).
- **Idioma:** si `WHISPER_LANGUAGE=auto`, no se envía el parámetro `language`. En caso contrario, se envía tal cual.

## 7. Persistencia

Solo SQLite en `DATA_DIR/bender.db`. Sin otros almacenes. Ver `docs/CONTRACTS.md` para el esquema cerrado.

## 8. MCP

- SDK oficial Python `mcp`.
- Transporte: **Streamable HTTP** en `GET/POST /mcp` (mismo puerto que la API) y un punto de entrada `bender-mcp` para transporte stdio.
- Herramientas de solo lectura: `list_meetings`, `get_meeting`, `search_meetings`, `ask_about_meetings`.
- `ask_about_meetings` consulta las transcripciones guardadas y responde con el LLM configurado; no inventa reuniones que no estén en la base de datos.

## 9. Presupuesto de recursos

| Recurso | Límite objetivo | Motivo |
|---|---|---|
| CPU | 2 vCPU | El navegador es el mayor consumidor; un job puede ocupar casi todo el núcleo |
| Memoria | 2 GiB | Chromium headless puede superar los 500 MiB; la web y el worker no deben competir |
| Disco | ≤ 10 GiB (contenedor + imagen) | Imagen Python + Chromium; el audio se borra tras 7 días |
| Audio retenido | ≤ 7 días | Un WAV de 16 kHz mono ocupa ~32 MiB por hora |
| Concurrencia | 1 reunión a la vez | Evita que dos navegadores compitan por CPU y memoria |

Si el LXC no tiene al menos 2 GiB, el bot puede fallar por falta de memoria. No se soporta ejecutar más de una reunión simultáneamente.

## 10. Estructura de repositorio propuesta

```text
bender/
├── docs/
│   ├── ARCHITECTURE.md
│   └── CONTRACTS.md
├── app/
│   ├── __init__.py
│   ├── main.py            # FastAPI, rutas, sesión y MCP
│   ├── config.py          # lectura de variables de entorno
│   ├── db.py              # esquema y acceso a SQLite
│   ├── jobs.py            # lanzamiento de subproceso del worker
│   ├── whisper.py         # cliente de transcripción
│   ├── llm.py             # cliente de resumen y de ask
│   ├── mcp_server.py      # herramientas MCP
│   ├── worker.py          # join, captura y procesamiento
│   ├── templates/         # páginas de administración mínimas
│   └── static/
├── scripts/
│   └── setup_session.py   # generación manual de sesión del bot
├── Dockerfile
├── .dockerignore
├── pyproject.toml
├── .env.example
└── README.md
```

## 11. Pruebas E2E y criterios de aceptación

- **E2E manual:** crear una reunión de Meet y una de Teams con una cuenta distinta a la del bot, lanzar el job desde la web, verificar que el bot entra, que se genera transcripción y resumen, y que la reunión aparece en el histórico.
- **E2E de API:** `POST /api/jobs` con una URL inválida devuelve 400; con una URL válida devuelve 202 y un job en `error` o `done`.
- **MCP:** llamar a `list_meetings` y `get_meeting` desde un cliente MCP y comprobar que devuelven lo que hay en SQLite.
- **Criterios de aceptación del producto:**
  - El bot entra solo en Meet y en Teams sin intervención humana.
  - No se usa cámara ni micrófono.
  - La transcripción y el resumen se generan sin intervención humana.
  - La web permite ver el histórico, borrar reuniones y cambiar la configuración.
  - El contenedor funciona con 2 vCPU y 2 GiB de memoria.
  - Ninguna parte del sistema requiere claves hardcodeadas.

## 12. Trade-offs y riesgos conocidos

- **Sin API oficial de Meet/Teams:** la unión depende de la interfaz web, que puede cambiar. Se mitiga con el perfil de sesión y con el uso de selectores estables de Playwright.
- **Una reunión a la vez:** se sacrifica paralelismo a cambio de un LXC pequeño.
- **Sesión manual:** si la sesión caduca, hay que regenerarla a mano; se prefiere esto a guardar contraseñas en el contenedor.
- **Whisper y LLM remotos:** si ambos caen, la reunión queda en `error` y hay que repetirla.
