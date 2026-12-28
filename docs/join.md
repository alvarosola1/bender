# Flujo «Unirse a la reunión»

## Causa raíz (reproducida 2026-12-28)

1. El botón decía «Unirme» y el manejador solo hacía algo si `POST /api/jobs`
   devolvía 2xx; en caso contrario no mostraba ningún mensaje.
2. El backend aceptaba `https://meet.google.com/` (sin código de reunión)
   como válido (`202`), porque solo comprobaba el dominio.
3. El worker no verificaba que hubiera entrado: si no encontraba el botón de
   entrada, seguía como si tal cosa y marcaba la reunión como procesada.
   Además, el servidor descartaba `stdout`/`stderr` del worker.

## Corrección

- `app/providers.py`: `is_valid_meeting_url()` exige código Meet
  `xxx-xxxx-xxx` o un identificador Teams concreto.
- `POST /api/jobs`: devuelve `400` con `message` accionable y registra
  `join_started` / `join_error` en JSON.
- Worker: hasta 2 intentos de pulsar «Join», verificación de entrada
  («Leave call»/micrófono/cámara), timeout de navegación 15 s,
  espera de fin 120 s y eventos estructurados
  `join_started`, `permissions`, `joined`, `error`.
- Formulario: botón «Unirse a la reunión», estado «Uniendo…» deshabilitado,
  mensaje en línea para errores de servidor y de red, sin `alert()`.

## Pruebas

```bash
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e . pytest httpx
.venv/bin/python -m pytest tests/ -q
python scripts/join_smoke.py   # con la venv activada / .venv/bin/python
```

`tests/test_join.py` cubre la validación de URL y el endpoint.
`scripts/join_smoke.py` levanta el servidor y verifica con Playwright que
una URL inválida muestra mensaje.

## Matriz de casos

| Caso | Comportamiento esperado |
|---|---|
| URL Meet válida con código | `202`, worker intenta unirse |
| `https://meet.google.com/` sin código | `400` + mensaje |
| Dominio distinto / texto libre | `400` + mensaje |
| Campo vacío | `400` |
| Sin sesión | `401` |
| Reunión con lobby | Bot pulsa «Ask to join» (hasta 2 intentos) |
| Sala ya llena / sin botón de entrada | `error` en BD, evento `error` |
| Corte de red en el navegador | Mensaje «No se pudo contactar…» |

Pendiente de verificación con reunión real en vivo: requiere una cuenta de
Meet/Teams activa, no disponible en el entorno local de la tarea.
