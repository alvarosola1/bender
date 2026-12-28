#!/bin/sh
set -e
export PYTHONPATH=/app
mkdir -p "${DATA_DIR:-/data}"
# Sink nulo de PulseAudio para la captura (ffmpeg -f pulse -i bender_sink.monitor).
pulseaudio -D --exit-idle-time=-1 2>/dev/null || true
pactl load-module module-null-sink sink_name=bender_sink 2>/dev/null || true
# Arranca el MCP HTTP en segundo plano si está pedido; si no, solo la web.
if [ "${MCP_SERVER_TRANSPORT:-stdio}" = "http" ]; then
  bender-mcp --transport http --port "${MCP_PORT:-8001}" &
fi
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
