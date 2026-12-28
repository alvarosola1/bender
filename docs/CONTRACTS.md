# Bender — Contratos

## 5. MCP

- Transporte stdio (`bender-mcp`, por defecto) y streamable HTTP (`POST /mcp`, puerto `MCP_PORT` por defecto 8001, token opcional `MCP_AUTH_TOKEN` con cabecera `Authorization: Bearer`).
- Herramientas (solo lectura): `list_meetings(limit, from_date, to_date, provider, query)`, `get_meeting(id)`, `get_meeting_transcript(id)`, `search_meetings(query, limit)` con FTS5 sin acentos sobre título, resumen y transcripción, y `ask_about_meetings(question, provider)`.
- Recursos: `bender://meetings/recent` y `bender://meetings/{id}`.

Ver el resto de contratos en el historial del repositorio.
