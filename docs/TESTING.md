# Pruebas E2E de Bender

## Plan

1. Levantar un LXC nuevo desde cero con `scripts/bender-pct.sh create` y
   verificar `GET /healthz`.
2. Reunión real de Google Meet: unión como Bender, grabación, transcripción
   Whisper remota, resumen LLM e histórico.
3. Reunión real de Microsoft Teams: mismo flujo.
4. Comprobar que el bot no publica cámara ni micrófono.
5. Reunión larga (> 45 min) y reunión con caída/reconexión de red.
6. Consulta del histórico vía cliente MCP y preguntas sobre reuniones.
7. Medición de CPU/RAM/disco durante una reunión.

## Resultados

| Prueba | Resultado | Evidencia |
|---|---|---|
| Despliegue LXC desde cero | OK (CT 120, 3072 MB, 2 vCPU) | `curl /healthz` → `{"status":"ok"}`, contenedor healthy, 53 MiB / 2 GiB |
| Meet E2E | No probado en esta ejecución | — |
| Teams E2E | No probado en esta ejecución | — |
| Sin cámara/micrófono | No probado en esta ejecución | — |
| Reunión larga / caída de red | No probado en esta ejecución | — |
| MCP | No probado en esta ejecución | — |
| Recursos | OK en reposo (0.15% CPU, 53 MiB) | `docker stats` tras build corregido |

*Defectos corregidos: `pip install .` con descubrimiento automático de
setuptools colgado; instalación de Playwright con `--prefix` no encontraba
el ejecutable (`python -m playwright`). Añadido `[tool.setuptools]
packages=["app"]` y `mkdir -p /ms-playwright`.
