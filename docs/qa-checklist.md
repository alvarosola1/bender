# QA — Checklist de aceptación (Bender)

Fecha: 2026-12-29. Ejecución: clone limpio desde `/home/hermes/bender-clone`
(HEAD `7d30189`), venv nuevo, servidor local en `127.0.0.1:8000`.
Docker no estaba disponible en el host de QA (`docker: command not found`),
por lo que el arranque validado fue el local sin Docker del README.

## Resultado global

- Tests: **34 passed** (`pytest -q`), 1 warning de deprecación de Starlette
  (`httpx` → `httpx2`), sin fallos.
- Lint: `ruff check .` — 1 error de orden de imports en `scripts/join_smoke.py`
  (corregido en este QA).
- Sin `console.log` ni `debugger` en `app/` ni `tests/` (`grep`).
- Arranque limpio: OK tras el workaround de `ensurepip` (ver `qa-report.md`).

## Checklist

### 1. Arranque limpio / README

| Ítem | Resultado | Evidencia |
|---|---|---|
| `python3 -m venv .venv` tal cual en README | ❌ en este host | `ensurepip is not available` (falta `python3-venv`). README actualizado con la nota. |
| `venv --without-pip` + `ensurepip` + `pip install -e . pytest httpx ruff` | ✅ | Instalación completada sin errores. |
| `cp .env.example .env`, cambio de contraseña/token y arranque con `uvicorn` | ✅ | `GET /healthz` → 200 `{"status":"ok"}`. |
| Login `POST /login` | ✅ | 303 → `/`. |

### 2. Unirse a la reunión (validación por API; sin reunión real externa)

| Caso | Resultado | Evidencia |
|---|---|---|
| URL válida `https://meet.google.com/abc-defg-hij` | ✅ | `POST /api/jobs` → 202 `{"id":1,"status":"pending"}`. |
| URL vacía `https://meet.google.com/` | ✅ | 400 `invalid_url` con mensaje accionable. |
| URL no Meet/Teams `https://example.com/x` | ✅ | 400 `invalid_url`. |
| Reunión real, lobby, sin permisos, reconexión (bot en vivo) | ⚠️ no verificado | Requiere navegador + sesión real de Meet/Teams; fuera del alcance del host de QA. Documentado en `docs/join.md`. |

### 3. Configuración (`GET/PUT/DELETE /config`)

| Ítem | Resultado | Evidencia |
|---|---|---|
| Esquema visible vía API | ✅ | 34 campos devueltos. |
| Editar campo válido | ✅ | `PUT {"values":{"BOT_DISPLAY_NAME":"BenderQA"}}` → 200. |
| Valor vacío / fuera de rango | ✅ | 400 en ambos casos (`PORT=99999` → "debe ser como máximo 65535"). |
| Secretos enmascarados | ✅ | `ADMIN_PASSWORD` y otros devueltos como `"***"` (`secret:true`). |
| Persistencia tras reinicio | ✅ | Tras reiniciar uvicorn, `BOT_DISPLAY_NAME` seguía `BenderQA`. |
| Reset por campo (`DELETE /config/{key}`) | ⚠️ no probado en vivo | Código presente en `app/main.py:106`; no ejecutado en esta pasada. |

### 4. UI y assets

| Ítem | Resultado | Evidencia |
|---|---|---|
| `/login` | ✅ | 200. |
| `GET /config` (autenticado) | ✅ | 200. |
| `favicon.ico`, `favicon-64.png`, `og-image.png`, `avatar-circle-256.png`, `empty-state.png` | ✅ | Todos 200; og-image 1200×630, favicon 64×64, avatar 256×256. |
| Recorrido visual desktop/móvil, consola, estados vacíos/carga/error | ⚠️ no verificado visualmente | No se capturó con navegador en esta pasada; se cubre por los tests de assets y de web existentes (34 en verde). |

## Pendiente manual para cierre completo

- [ ] Unirse a una reunión real de Meet y de Teams (lobby, sin permisos, reconexión).
- [ ] Recorrido visual desktop y móvil de todas las pantallas con captura.
- [ ] Reset por campo en la UI.
