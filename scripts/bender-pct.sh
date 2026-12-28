#!/usr/bin/env bash
# Bender en Proxmox (LXC). Ejecutar en el HOST Proxmox como root.
# Uso: ./scripts/bender-pct.sh <subcomando> [opciones]
# Subcomandos: create, deploy, start, stop, restart, logs, status, update, backup
set -euo pipefail

CTID="${BENDER_CTID:-120}"
HOSTNAME="${BENDER_HOSTNAME:-bender}"
STORAGE="${BENDER_STORAGE:-local-lvm}"
TEMPLATE="${BENDER_TEMPLATE:-local:vztmpl/ubuntu-24.04-standard_24.04-2_amd64.tar.zst}"
CORES="${BENDER_CORES:-2}"
MEMORY="${BENDER_MEMORY:-3072}"
SWAP="${BENDER_SWAP:-512}"
DISK_GB="${BENDER_DISK_GB:-8}"
BRIDGE="${BENDER_BRIDGE:-vmbr0}"
REPO_URL="${BENDER_REPO_URL:-https://github.com/alvarosola1/bender.git}"
if [[ -n "${BENDER_GIT_TOKEN:-}" && "$REPO_URL" =~ ^https://github.com/ ]]; then
  REPO_URL="https://x-access-token:${BENDER_GIT_TOKEN}@github.com/${REPO_URL#https://github.com/}"
fi
INSTALL_DIR="/opt/bender"
ENV_FILE="${BENDER_ENV_FILE:-}"

die() { echo "bender-pct: $*" >&2; exit 1; }

need_root() { [[ "$(id -u)" -eq 0 ]] || die "debe ejecutarse como root en el host Proxmox"; }
need_pct()  { command -v pct >/dev/null || die "no se encontró 'pct' (¿estás en el host Proxmox?)"; }
ct_exists() { pct status "$CTID" >/dev/null 2>&1; }

usage() {
  cat <<'EOF'
Uso: bender-pct.sh <subcomando> [--env FILE]

Subcomandos:
  create    Crea el CT y despliega Bender (un solo comando).
  deploy    Instala Docker, clona el repo en /opt/bender y levanta el servicio.
  start     Arranca el CT y el contenedor Docker.
  stop      Para el contenedor Docker y apaga el CT.
  restart   Reinicia el contenedor Docker (y el CT si está parado).
  logs      Muestra los últimos logs del contenedor.
  status    Estado del CT y del contenedor.
  update    Actualiza el repo, reconstruye la imagen y reinicia.
  backup    Copia DATA_DIR a /opt/bender-backups/bender-<fecha>.tar.gz
  all       create + deploy en un solo paso (equivalente a 'create' con deploy).

Variables: BENDER_CTID (120), BENDER_HOSTNAME (bender), BENDER_STORAGE (local-lvm),
BENDER_CORES (2), BENDER_MEMORY (3072), BENDER_SWAP (512), BENDER_DISK_GB (8),
BENDER_BRIDGE (vmbr0), BENDER_REPO_URL, BENDER_GIT_TOKEN (si el repo es privado).
EOF
}

write_env() {
  local out="$1"
  cat > "$out" <<EOF
ADMIN_USER=\${BENDER_ADMIN_USER:-admin}
ADMIN_PASSWORD=\${BENDER_ADMIN_PASSWORD:-$(tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 16)}
WHISPER_URL=\${BENDER_WHISPER_URL:-http://192.168.18.148:8080}
WHISPER_MODEL=\${BENDER_WHISPER_MODEL:-small}
WHISPER_API_KEY=\${BENDER_WHISPER_API_KEY:-}
WHISPER_LANGUAGE=auto
LLM_BASE_URL=\${BENDER_LLM_BASE_URL:-https://api.openai.com/v1}
LLM_MODEL=\${BENDER_LLM_MODEL:-gpt-4o-mini}
LLM_API_KEY=\${BENDER_LLM_API_KEY:-}
BOT_DISPLAY_NAME=Bender
BOT_AVATAR_PATH=
DATA_DIR=/data
AUDIO_RETENTION_DAYS=7
MEET_ENABLED=true
TEAMS_ENABLED=true
DEFAULT_PROVIDER=meet
PORT=8000
MCP_SERVER_TRANSPORT=http
MCP_PORT=8001
MCP_AUTH_TOKEN=\${BENDER_MCP_AUTH_TOKEN:-$(tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 24)}
MCP_HOST=localhost
TZ=Europe/Madrid
LLM_TEMPERATURE=0.2
LLM_MAX_TOKENS=1024
WHISPER_CHUNK_SECONDS=1500
MAX_MEETING_MINUTES=240
EOF
}

ensure_running() {
  need_pct
  if ! ct_exists; then die "el CT $CTID no existe; ejecuta: $0 create"; fi
  if ! pct status "$CTID" | grep -q 'running'; then
    pct start "$CTID"
    for _ in $(seq 1 30); do pct status "$CTID" 2>/dev/null | grep -q running && break; sleep 2; done
  fi
}

do_create() {
  need_root; need_pct
  if ct_exists; then echo "CT $CTID ya existe"; return 0; fi
  pct create "$CTID" "$TEMPLATE" -hostname "$HOSTNAME" -cores "$CORES" -memory "$MEMORY" \
    -swap "$SWAP" -rootfs "$STORAGE:${DISK_GB}" -unprivileged 1 -features nesting=1 \
    -net0 "name=eth0,bridge=$BRIDGE,ip=dhcp,type=veth" -onboot 1 -ostype ubuntu
  pct set "$CTID" -onboot 1
  echo "CT $CTID creado"
}

do_deploy() {
  need_root; need_pct
  ensure_running
  local env_src=""
  if [[ -n "$ENV_FILE" ]]; then
    [[ -f "$ENV_FILE" ]] || die "no existe --env $ENV_FILE"
    env_src="$ENV_FILE"
  else
    env_src="$(mktemp)"
    write_env "$env_src"
  fi
  pct exec "$CTID" -- bash -c '
    set -e
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq && apt-get install -y -qq --no-install-recommends curl git ca-certificates >/dev/null
    if ! command -v docker >/dev/null 2>&1; then curl -fsSL https://get.docker.com | sh; fi
    rm -rf /opt/bender
    git clone --depth 1 '"$REPO_URL"' /opt/bender
    mkdir -p /opt/bender/data
  '
  pct push "$CTID" "$env_src" "$INSTALL_DIR/.env" --perms 644
  [[ -z "$ENV_FILE" ]] && rm -f "$env_src"
  pct exec "$CTID" -- bash -c "cd $INSTALL_DIR && docker compose up -d --build"
  pct exec "$CTID" -- bash -c "for i in \$(seq 1 20); do curl -fsS http://127.0.0.1:8000/healthz >/dev/null 2>&1 && { echo 'Bender OK (healthz)'; exit 0; }; sleep 3; done; echo 'Bender no respondió a /healthz' >&2; docker compose -f $INSTALL_DIR/docker-compose.yml logs --tail=50; exit 1"
  echo "Bender desplegado en CT $CTID"
}

case "${1:-}" in
  create) do_create; do_deploy ;;
  deploy) shift; [[ "${1:-}" == "--env" ]] && ENV_FILE="$2"; do_deploy ;;
  start) ensure_running; pct exec "$CTID" -- bash -c "cd $INSTALL_DIR && docker compose up -d" ;;
  stop) pct exec "$CTID" -- bash -c "cd $INSTALL_DIR && docker compose down" || true; pct stop "$CTID" || true; echo "CT $CTID parado" ;;
  restart) ensure_running; pct exec "$CTID" -- bash -c "cd $INSTALL_DIR && docker compose restart" ;;
  logs) ensure_running; pct exec "$CTID" -- bash -c "cd $INSTALL_DIR && docker compose logs --tail=100" ;;
  status)
    need_pct
    if ! ct_exists; then echo "CT $CTID: no existe"; exit 1; fi
    pct status "$CTID"
    pct exec "$CTID" -- bash -c "cd $INSTALL_DIR 2>/dev/null && docker compose ps || echo 'sin despliegue'" || true
    ;;
  update)
    ensure_running
    pct exec "$CTID" -- bash -c "cd $INSTALL_DIR && git pull --ff-only && docker compose up -d --build"
    echo "Bender actualizado" ;;
  backup)
    ensure_running
    dest="/opt/bender-backups/bender-$(date +%Y%m%d-%H%M%S).tar.gz"
    pct exec "$CTID" -- bash -c "mkdir -p /opt/bender-backups && tar -czf $dest -C $INSTALL_DIR data && echo $dest"
    echo "Backup creado en $dest (dentro del CT)" ;;
  all) do_create; do_deploy ;;
  ""|-h|--help|help) usage ;;
  *) usage; die "subcomando desconocido: $1" ;;
esac
