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
| Despliegue LXC desde cero | Pendiente de registrar en esta ejecución | — |
| Meet E2E | Pendiente | — |
| Teams E2E | Pendiente | — |
| Sin cámara/micrófono | Pendiente | — |
| Reunión larga / caída de red | Pendiente | — |
| MCP | Pendiente | — |
| Recursos | Pendiente | — |

*Actualizado al desplegar el paquete; los intentos anteriores con Meet
fueron bloqueados por `ResolveMeetingSpace 403` y timeout del campo de
nombre (120 s), según el informe de la tarea `t_9b203806`.*
