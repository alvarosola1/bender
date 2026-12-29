# QA — Informe (Bender)

Fecha: 2026-12-29. Ejecución sobre clone limpio (HEAD `7d30189`), sin tocar el
repo principal hasta aplicar los fixes indicados abajo.

## Bugs encontrados y fixes aplicados

1. **Ruff: import block desordenado en `scripts/join_smoke.py`** (I001).
   Fix: línea en blanco añadida tras los imports. `ruff check .` vuelve a limpio.
2. **README: el arranque local no funcionaba en un Debian/Ubuntu sin
   `python3-venv`.** `python3 -m venv .venv` fallaba con
   `ensurepip is not available`. Fix: nota en el README con
   `sudo apt install python3-venv`.

## Verificado sin cambios

- Suite completa: **34 passed** (`pytest -q`), un solo comando (`make test`).
- `GET /healthz` 200, login 303, `GET /config` 200 tras arranque limpio.
- Config: PUT válido 200; valores vacíos/fuera de rango 400; secretos
  enmascarados (`"***"`); cambio de `BOT_DISPLAY_NAME` persistió tras reinicio.
- Join por API: URL válida 202; `https://meet.google.com/` y dominio ajeno 400
  con mensaje accionable.
- Assets servidos: favicon, og-image (1200×630) y avatar (256×256) responden 200.
- Sin `console.log`/`debugger` en `app/` ni `tests/`.

## Riesgos / known issues

- **No verificado en vivo en esta pasada:** reunión real (Meet y Teams, lobby,
  sin permisos, reconexión), recorrido visual desktop/móvil de pantallas,
  reset por campo en la UI y arranque con Docker (el host de QA no tiene
  `docker`). Quedan marcados en `docs/qa-checklist.md`.
- Warning de deprecación de Starlette: `httpx` con `TestClient` → usar
  `httpx2` en el futuro. No bloqueante.
- `pip` no estaba en el venv principal del repo de trabajo; la QA se hizo con
  un venv independiente. `make test` sigue funcionando con el venv existente.
