#!/usr/bin/env bash
# ============================================================================
# Bender — helper script de despliegue en Proxmox VE (LXC nativo)
#
# Patrón inspirado en los Proxmox VE Helper Scripts de la comunidad
# (community-scripts/ProxmoxVE): el script se ejecuta en la CONSOLA DEL HOST
# PVE como root, crea el contenedor LXC con `pct create`, monta el directorio
# de datos del host dentro del CT (bind mount mp0) y ejecuta el instalador
# dentro del contenedor vía `pct exec`.
#
# Bender corre NATIVO dentro del LXC: venv de Python 3 + unidades systemd
# (bender.service y bender-mcp.service). SIN Docker dentro del contenedor.
#
# Uso:
#   bash bender-pct.sh create                 # crea el CT y despliega (todo en uno)
#   bash bender-pct.sh create --env miodenv   # con .env propio
#   bash bender-pct.sh deploy                 # reinstala/actualiza la app en el CT
#   bash bender-pct.sh status|logs|update|backup|destroy
#
# Variables (prefijo BENDER_, editables por entorno):
#   BENDER_CTID=120        BENDER_HOSTNAME=bender
#   BENDER_STORAGE=local-lvm
#   BENDER_TEMPLATE=(auto: ubuntu-24.04, si no hay se descarga)
#   BENDER_CORES=2         BENDER_MEMORY=3072    BENDER_SWAP=512
#   BENDER_DISK_GB=8       BENDER_BRIDGE=vmbr0
#   BENDER_REPO_URL=https://github.com/alvarosola1/bender.git
#   BENDER_GIT_TOKEN=*** repo privado)
#   BENDER_DATA_DIR=/opt/bender-data   (directorio del host montado en el CT)
#   BENDER_ENV_FILE=/ruta/.env         (.env propio en lugar del generado)
# ============================================================================
set -euo pipefail

APP="bender"
CTID=${BENDER_CTID:-120}
HOSTNAME=${BENDER_HOSTNAME:-bender}
STORAGE=${BENDER_STORAGE:-local-lvm}
TEMPLATE=${BENDER_TEMPLATE:-}
CORES=${BENDER_CORES:-2}
MEMORY=${BENDER_MEMORY:-3072}
SWAP=${BENDER_SWAP:-512}
DISK_GB=${BENDER_DISK_GB:-8}
BRIDGE=${BENDER_BRIDGE:-vmbr0}
REPO_URL=${BENDER_REPO_URL:-https://github.com/alvarosola1/bender.git}
GIT_TOKEN=${BENDER_GIT_TOKEN:-}
DATA_DIR_HOST=${BENDER_DATA_DIR:-/opt/bender-data}   # en el host PVE
DATA_DIR_CT="/opt/bender/data"                          # dentro del CT
INSTALL_DIR="/opt/bender"
ENV_FILE=${BENDER_ENV_FILE:-}
RECONFIGURE=0
# Host de Whisper: si ya resuelve (p.ej. idempia.es), las URLs por defecto son
# válidas y el script evita repetir el asistente interactivo en re-deploys.
WHISPER_HOST="${BENDER_WHISPER_HOST:-whisper.idempia.es}"

# Colores (estilo community-scripts)
if [[ -t 1 ]]; then
  C_RESET=$'\e[0m'; C_INFO=$'\e[36m'; C_OK=$'\e[32m'; C_WARN=$'\e[33m'; C_ERR=$'\e[31m'
else
  C_RESET=""; C_INFO=""; C_OK=""; C_WARN=""; C_ERR=""
fi

msg_info() { echo "${C_INFO}[i]${C_RESET} $*"; }
msg_ok()   { echo "${C_OK}[+]${C_RESET} $*"; }
msg_warn() { echo "${C_WARN}[!]${C_RESET} $*"; }
msg_error(){ echo "${C_ERR}[x]${C_RESET} $*" >&2; }
die()      { msg_error "$*"; exit 1; }

# ----------------------------------------------------------------------------
# Banner (estilo community-scripts)
# ----------------------------------------------------------------------------
show_banner() {
  echo
  echo "${C_INFO}══════════════════════════════════════════════════════════════${C_RESET}"
  echo "${C_INFO}   Bender — bot de reuniones · helper script Proxmox VE${C_RESET}"
  echo "${C_INFO}   LXC nativo · venv Python · systemd · sin Docker${C_RESET}"
  echo "${C_INFO}══════════════════════════════════════════════════════════════${C_RESET}"
  echo "   CT: $CTID   host: $HOSTNAME   storage: $STORAGE"
  echo "   repo: $REPO_URL"
  echo
}

need_root() { [[ "$(id -u)" -eq 0 ]] || die "debe ejecutarse como root en el host Proxmox"; }
need_pct()  { command -v pct >/dev/null || die "no se encontró 'pct' (¿estás en el host Proxmox?)"; }
ct_exists() { pct status "$CTID" >/dev/null 2>&1; }
ct_running(){ pct status "$CTID" 2>/dev/null | grep -q running; }

# URL de clone con token embebido si se aporta
repo_url_auth() {
  local url="$REPO_URL"
  if [[ -n "$GIT_TOKEN" && "$url" == https://github.com/* ]]; then
    url="https://x-access-token:***}@github.com/${url#https://github.com/}"
  fi
  echo "$url"
}

# ----------------------------------------------------------------------------
# Plantilla: la primera ubuntu-24.04 disponible; si no hay, se descarga.
# ----------------------------------------------------------------------------
find_template() {
  if [[ -n "$TEMPLATE" ]]; then echo "$TEMPLATE"; return 0; fi
  local t
  t="$(pveam list local 2>/dev/null | grep -oE 'local:vztmpl/ubuntu-24\.04-standard[^ ]*' | head -1 || true)"
  if [[ -z "$t" ]]; then
    msg_info "Descargando plantilla ubuntu-24.04…"
    pveam download local ubuntu-24.04-standard_24.04-2_amd64.tar.zst >/dev/null \
      || die "no se pudo descargar la plantilla ubuntu-24.04"
    t="local:vztmpl/ubuntu-24.04-standard_24.04-2_amd64.tar.zst"
  fi
  echo "$t"
}

ensure_running() {
  need_pct
  ct_exists || die "el CT $CTID no existe; ejecuta: $0 create"
  if ! ct_running; then
    msg_info "Arrancando CT $CTID…"
    pct start "$CTID"
    for _ in $(seq 1 30); do ct_running && break; sleep 2; done
    ct_running || die "el CT $CTID no arrancó"
  fi
}

ct_ip() {
  pct exec "$CTID" -- hostname -I 2>/dev/null | awk '{print $1}' || true
}

# ----------------------------------------------------------------------------
# .env por defecto (mismas claves que el esquema de configuración de Bender)
# ----------------------------------------------------------------------------
write_env() {
  local out="$1"
  # Nota: ${BENDER_*:-default} se expande AQUÍ (generación), no dentro del CT:
  # systemd EnvironmentFile no expande variables, así que el .env debe
  # contener valores concretos.
  cat > "$out" <<EOF
ADMIN_USER=${BENDER_ADMIN_USER:-admin}
ADMIN_PASSWORD=${BENDER_ADMIN_PASSWORD:-$(tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 16)}
WHISPER_URL=${BENDER_WHISPER_URL:-http://192.168.18.33:8001}
WHISPER_MODEL=${BENDER_WHISPER_MODEL:-Systran/faster-whisper-large-v3}
WHISPER_API_KEY=${BENDER_WHISPER_API_KEY:-}
WHISPER_LANGUAGE=auto
LLM_BASE_URL=${BENDER_LLM_BASE_URL:-http://192.168.18.33:8090/v1}
LLM_MODEL=${BENDER_LLM_MODEL:-qwen4}
LLM_API_KEY=${BENDER_LLM_API_KEY:-}
BOT_DISPLAY_NAME=Bender
BOT_AVATAR_PATH=
DATA_DIR=$DATA_DIR_CT
AUDIO_RETENTION_DAYS=7
MEET_ENABLED=true
TEAMS_ENABLED=true
DEFAULT_PROVIDER=meet
PORT=8000
MCP_SERVER_TRANSPORT=http
MCP_PORT=8001
MCP_AUTH_TOKEN=${BENDER_MCP_AUTH_TOKEN:-$(tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 24)}
MCP_HOST=0.0.0.0
TZ=Europe/Madrid
LLM_TEMPERATURE=0.2
LLM_MAX_TOKENS=1024
WHISPER_CHUNK_SECONDS=1500
MAX_MEETING_MINUTES=240
STT_BACKEND=tinyasr
TINYASR_CLI=/opt/bender/bin/tinyasr_cli
TINYASR_MODELS_DIR=/opt/bender/models
TINYASR_LANGUAGE=es
TINYASR_BEAM=4
TINYASR_THREADS=0
TINYASR_PARA=true
TINYASR_TIMEOUT_SECONDS=1800
PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
EOF
}

# Normaliza un .env cuyo valor es literal ${VAR} o ${VAR:-default}
# (sintaxis de expansión que systemd EnvironmentFile NO interpreta):
# sustituye cada valor por su default. Solo toca líneas con ese patrón.
normalize_env_file() {
  local f="$1"
  sed -E -i \
    -e 's/^([A-Za-z_][A-Za-z0-9_]*)=\$\{[A-Za-z_][A-Za-z0-9_]*:-\}$/\1=/' \
    -e 's/^([A-Za-z_][A-Za-z0-9_]*)=\$\{[A-Za-z_][A-Za-z0-9_]*:-[^}]*\}$/\1=\2/' \
    -e 's/^([A-Za-z_][A-Za-z0-9_]*)=\$\{[A-Za-z_][A-Za-z0-9_]*\}$/\1=/' \
    "$f"
}

# ----------------------------------------------------------------------------
# Configuración interactiva (asistente de primera instalación)
#
# Pide por consola los valores principales mostrando el default entre
# corchetes: Enter lo conserva, cualquier texto lo sustituye. Se salta con
# --env FILE, -y (no interactivo) o cuando el .env del CT ya es bueno y el host
# de Whisper resuelve (re-deploy típico). --reconfigure lo fuerza.
# ----------------------------------------------------------------------------
ask_var() { # ask_var PROMPT DEFAULT CLAVE_BENDER  (Enter conserva el default)
  local __prompt="$1" __def="$2" __var="$3" __resp=""
  if [[ -n "${!__var:-}" ]]; then
    __def="${!__var}"                     # BENDER_* del entorno manda como default
  fi
  local __shown="$__def"
  [[ -z "$__shown" ]] && __shown="(vacío)"
  if [[ -t 0 ]]; then
    read -r -p "    ${__prompt} [${__shown}]: " __resp || __resp=""
  fi
  printf -v "$__var" '%s' "${__resp:-$__def}"
  export "$__var"
}

load_env_defaults() { # carga un .env (ya normalizado) como defaults del asistente
  local f="$1" k v
  while IFS='=' read -r k v; do
    [[ "$k" =~ ^[A-Z_]+$ ]] || continue
    case "$k" in
      ADMIN_USER|ADMIN_PASSWORD|WHISPER_URL|WHISPER_MODEL|WHISPER_API_KEY|LLM_BASE_URL|LLM_MODEL|LLM_API_KEY|MCP_AUTH_TOKEN)
        [[ -z "${!k:-}" ]] && export "BENDER_${k}=$v" ;;
    esac
  done < "$f"
}

prompt_first_config() {
  msg_info "Configuración inicial de Bender (Enter = valor entre corchetes):"
  ask_var "Usuario admin"              "admin"                                  BENDER_ADMIN_USER
  ask_var "Password admin"             "$(tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 16)" BENDER_ADMIN_PASSWORD
  ask_var "URL del servidor Whisper"   "http://${WHISPER_HOST}:8001"            BENDER_WHISPER_URL
  ask_var "Modelo Whisper"             "Systran/faster-whisper-large-v3"        BENDER_WHISPER_MODEL
  ask_var "API key Whisper (opcional)" ""                                       BENDER_WHISPER_API_KEY
  ask_var "URL base del LLM (OpenAI-compatible)" "http://192.168.18.33:8090/v1" BENDER_LLM_BASE_URL
  ask_var "Modelo LLM"                 "qwen4"                                  BENDER_LLM_MODEL
  ask_var "API key del LLM (opcional)" ""                                       BENDER_LLM_API_KEY
  ask_var "Token del servidor MCP"     "$(tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 24)" BENDER_MCP_AUTH_TOKEN
  msg_ok "Configuración lista"
}

want_interactive_env() {
  # 1) sin --env explícito  2) sin -y  3) TTY  4) --reconfigure fuerza
  [[ -n "$ENV_FILE" ]] && return 1
  [[ "$FORCE" == "1" ]] && return 1
  [[ ! -t 0 ]] && return 1
  [[ "$RECONFIGURE" == "1" ]] && return 0
  # Re-deploy con .env bueno y Whisper resolviendo: no molestar
  if [[ "$KEEP_ENV" == "1" ]] && getent hosts "$WHISPER_HOST" >/dev/null 2>&1; then
    return 1
  fi
  return 0
}

# ----------------------------------------------------------------------------
# create: CT nuevo con bind mount de datos del host
# ----------------------------------------------------------------------------
do_create() {
  need_root; need_pct
  if ct_exists; then
    msg_warn "CT $CTID ya existe; se reuse (deploy lo reinstalará)"
    return 0
  fi
  local tmpl
  tmpl="$(find_template)"
  mkdir -p "$DATA_DIR_HOST"
  # LXC no privilegiado: el uid 10001 dentro del CT se mapea a 100000+10001
  # en el host (base userns de PVE 9). Chowneando a 10001 en el host el
  # servicio ve el directorio como overflow (65534) y no puede escribir.
  chown -R 110001:110001 "$DATA_DIR_HOST"
  msg_info "Creando CT $CTID desde $tmpl…"
  pct create "$CTID" "$tmpl" \
    -hostname "$HOSTNAME" \
    -cores "$CORES" -memory "$MEMORY" -swap "$SWAP" \
    -rootfs "$STORAGE:${DISK_GB}" \
    -unprivileged 1 \
    -features nesting=1,keyctl=1 \
    -net0 "name=eth0,bridge=$BRIDGE,ip=dhcp" \
    -mp0 "$DATA_DIR_HOST,mp=$DATA_DIR_CT" \
    -onboot 1 \
    -ostype ubuntu \
    -description "Bender - bot de reuniones (nativo, sin Docker)" \
    >/dev/null
  msg_ok "CT $CTID creado (mp0: $DATA_DIR_HOST -> $DATA_DIR_CT)"
}

# Pide los valores de configuración al usuario (solo si hay terminal y no -y).
# Si una variable BENDER_* ya viene definida, se respeta sin preguntar.
# Pulsa Enter para aceptar el valor por defecto mostrado.
prompt_config() {
  [[ -t 0 && "${FORCE:-0}" != "1" ]] || return 0
  [[ -n "${ENV_FILE:-}" ]] && return 0
  if pct exec "$CTID" -- test -f "$INSTALL_DIR/.env" 2>/dev/null; then
    return 0
  fi
  echo
  msg_info "Configuración inicial (pulsa Enter para aceptar el valor por defecto):"
  local gen_pw gen_tok ans
  gen_pw="$(tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 16)"
  gen_tok="$(tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 24)"
  if [[ -z "${BENDER_ADMIN_USER:-}" ]]; then
    read -r -p "  Usuario admin [admin]: " ans || true
    BENDER_ADMIN_USER="${ans:-admin}"
  fi
  if [[ -z "${BENDER_ADMIN_PASSWORD:-}" ]]; then
    read -r -s -p "  Contraseña admin [$gen_pw]: " ans || true; echo
    BENDER_ADMIN_PASSWORD="${ans:-$gen_pw}"
  fi
  if [[ -z "${BENDER_WHISPER_URL:-}" ]]; then
    read -r -p "  URL de Whisper [http://192.168.18.33:8001]: " ans || true
    BENDER_WHISPER_URL="${ans:-http://192.168.18.33:8001}"
  fi
  if [[ -z "${BENDER_WHISPER_MODEL:-}" ]]; then
    read -r -p "  Modelo Whisper [Systran/faster-whisper-large-v3]: " ans || true
    BENDER_WHISPER_MODEL="${ans:-Systran/faster-whisper-large-v3}"
  fi
  if [[ -z "${BENDER_LLM_BASE_URL:-}" ]]; then
    read -r -p "  URL base del LLM [http://192.168.18.33:8090/v1]: " ans || true
    BENDER_LLM_BASE_URL="${ans:-http://192.168.18.33:8090/v1}"
  fi
  if [[ -z "${BENDER_LLM_MODEL:-}" ]]; then
    read -r -p "  Modelo LLM [qwen4]: " ans || true
    BENDER_LLM_MODEL="${ans:-qwen4}"
  fi
  if [[ -z "${BENDER_MCP_AUTH_TOKEN:-}" ]]; then
    read -r -p "  Token MCP [$gen_tok]: " ans || true
    BENDER_MCP_AUTH_TOKEN="${ans:-$gen_tok}"
  fi
  export BENDER_ADMIN_USER BENDER_ADMIN_PASSWORD BENDER_WHISPER_URL \
         BENDER_WHISPER_MODEL BENDER_LLM_BASE_URL BENDER_LLM_MODEL BENDER_MCP_AUTH_TOKEN
}

# ----------------------------------------------------------------------------
# deploy: instalador NATIVO ejecutado dentro del CT (sin Docker)
# ----------------------------------------------------------------------------
do_deploy() {
  need_root; need_pct
  ensure_running
  prompt_config

  # Permisos del data dir (lado HOST): uid 10001 dentro == 110001 en el host
  # (base userns 100000). Sin esto, SQLite no puede crear bender.db dentro
  # del bind mount y API/UI revientan con "unable to open database file".
  mkdir -p "$DATA_DIR_HOST"
  chown -R 110001:110001 "$DATA_DIR_HOST"

  # .env: propio o generado
  local env_src=""
  if [[ -n "$ENV_FILE" ]]; then
    [[ -f "$ENV_FILE" ]] || die "no existe --env $ENV_FILE"
    env_src="$ENV_FILE"
  else
    env_src="$(mktemp)"
    write_env "$env_src"
  fi

  local mcp_transport
  mcp_transport="$(grep -E '^MCP_SERVER_TRANSPORT=' "$env_src" | cut -d= -f2 || echo http)"

  # .env: conservar el existente en re-deploys (salvo --env explícito)
  local keep_env=0
  if [[ -z "$ENV_FILE" ]] && pct exec "$CTID" -- test -f "$INSTALL_DIR/.env" 2>/dev/null; then
    keep_env=1
    msg_info ".env existente en el CT: se conserva (usa --env FILE para forotar)"
    # Self-heal: un .env escrito por un helper antiguo contiene literales
    # ${VAR:-default} que systemd EnvironmentFile no expande (login con el
    # literal, URLs rotas…) → se normaliza a valores concretos.
    local tmp_env
    tmp_env="$(mktemp)"
    pct exec "$CTID" -- cat "$INSTALL_DIR/.env" > "$tmp_env"
    if grep -qE '^[A-Za-z_][A-Za-z0-9_]*=\$\{' "$tmp_env"; then
      msg_info ".env con variables sin expandir: normalizando a valores concretos…"
      normalize_env_file "$tmp_env"
      pct push "$CTID" "$tmp_env" "$INSTALL_DIR/.env" --perms 640
      msg_ok ".env normalizado (mismos valores, ya sin \${…})"
    fi
    rm -f "$tmp_env"
  fi

  msg_info "Instalando dependencias del sistema en el CT…"
  pct exec "$CTID" -- bash -s <<'INSTALL_EOF'
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3 python3-venv python3-pip git curl ca-certificates \
  ffmpeg pulseaudio pulseaudio-utils \
  libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
  libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 \
  libasound2t64 libpango-1.0-0 libcairo2 libatspi2.0-0 libx11-6 libxcb1 \
  libxext6 libxi6 libxtst6 libxshmfence1 libxkbfile1 libatomic1 >/dev/null
# Usuario de servicio (mismo uid que la imagen Docker original)
id -u bender >/dev/null 2>&1 || useradd --system --create-home --uid 10001 --shell /usr/sbin/nologin bender
INSTALL_EOF

  msg_info "Clonando/actualizando el código en $INSTALL_DIR…"
  local auth_url
  auth_url="$(repo_url_auth)"
  pct exec "$CTID" -- bash -c "
    set -e
    if [[ -d $INSTALL_DIR/.git ]]; then
      git -C $INSTALL_DIR fetch --depth 1 origin main && git -C $INSTALL_DIR reset --hard origin/main
    else
      tmpdir=\$(mktemp -d)
      git clone --depth 1 '$auth_url' \$tmpdir/clone
      # Vacía INSTALL_DIR sin tocar el bind mount 'data' (está ocupado)
      find $INSTALL_DIR -mindepth 1 -maxdepth 1 ! -name data -exec rm -rf {} + 2>/dev/null || true
      mkdir -p $INSTALL_DIR
      cp -a \$tmpdir/clone/. $INSTALL_DIR/
      rm -rf \$tmpdir
    fi
  "

  msg_info "Creando venv e instalando Bender…"
  pct exec "$CTID" -- bash -c "
    set -e
    python3 -m venv $INSTALL_DIR/.venv
    $INSTALL_DIR/.venv/bin/pip install --no-cache-dir --upgrade pip >/dev/null
    $INSTALL_DIR/.venv/bin/pip install --no-cache-dir $INSTALL_DIR >/dev/null
  "

  msg_info "Instalando Chromium de Playwright (uniéndose a reuniones)…"
  pct exec "$CTID" -- bash -c "
    export PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
    $INSTALL_DIR/.venv/bin/python -m playwright install --with-deps chromium >/dev/null 2>&1 \
      || $INSTALL_DIR/.venv/bin/python -m playwright install --with-deps chromium
  "

  # Motor STT TinyASR embebido (idempotente: si ya está instalado, sale rápido).
  # Se instala salvo que el .env pida explícitamente whisper (rollback).
  local stt_backend
  stt_backend="$(pct exec "$CTID" -- grep -E '^STT_BACKEND=' "$INSTALL_DIR/.env" 2>/dev/null | cut -d= -f2 || true)"
  if [[ "$stt_backend" != "whisper" ]]; then
    msg_info "Instalando motor STT TinyASR embebido…"
    pct exec "$CTID" -- bash "$INSTALL_DIR/scripts/install-tinyasr.sh" \
      || msg_warn "install-tinyasr.sh falló; Bender usará whisper hasta resolverlo (revisa con: pct exec $CTID -- bash $INSTALL_DIR/scripts/install-tinyasr.sh)"
  else
    msg_info "STT_BACKEND=whisper: se omite la instalación de TinyASR (rollback)"
  fi

  # .env dentro del CT (salvo que se conserve el existente)
  if [[ "$keep_env" == "0" ]]; then
    pct push "$CTID" "$env_src" "$INSTALL_DIR/.env" --perms 640
  fi
  [[ -z "$ENV_FILE" ]] && rm -f "$env_src"
  pct exec "$CTID" -- bash -c "
    set -e
    chown root:bender $INSTALL_DIR/.env
    # chown recursivo sin tocar el bind mount (punto de montaje ni contenido)
    find $INSTALL_DIR -mindepth 1 ! -path '$DATA_DIR_CT' ! -path '$DATA_DIR_CT/*' -exec chown -h bender:bender {} +
    # contenido del bind mount (sin cambiar el punto de montaje)
    find $DATA_DIR_CT -mindepth 1 -exec chown -h bender:bender {} + 2>/dev/null || true
  "

  # Unidades systemd (heredoc sin comillar: $INSTALL_DIR se expande en el host)
  msg_info "Configurando servicios systemd…"
  pct exec "$CTID" -- bash -c "cat > /etc/systemd/system/bender.service <<UNIT
[Unit]
Description=Bender - bot de reuniones (web + API)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=bender
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$INSTALL_DIR/.env
Environment=PYTHONUNBUFFERED=1
Environment=XDG_RUNTIME_DIR=/run/bender
RuntimeDirectory=bender
ExecStartPre=+/bin/bash -c 'mkdir -p $DATA_DIR_CT; chown -R bender:bender $DATA_DIR_CT 2>/dev/null || true'
ExecStartPre=-/usr/bin/pulseaudio --daemonize --exit-idle-time=-1
ExecStartPre=-/usr/bin/pactl load-module module-null-sink sink_name=bender_sink
ExecStart=$INSTALL_DIR/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT"

  if [[ "$mcp_transport" == "http" ]]; then
    pct exec "$CTID" -- bash -c "cat > /etc/systemd/system/bender-mcp.service <<UNIT
[Unit]
Description=Bender - servidor MCP (streamable-http)
After=network-online.target bender.service
Wants=network-online.target

[Service]
Type=simple
User=bender
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$INSTALL_DIR/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=$INSTALL_DIR/.venv/bin/bender-mcp --transport http --port 8001
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT"
  fi

  pct exec "$CTID" -- bash -c "
    systemctl daemon-reload
    systemctl enable -q bender.service
    systemctl restart bender.service
    if [[ -f /etc/systemd/system/bender-mcp.service ]]; then
      systemctl enable -q bender-mcp.service
      systemctl restart bender-mcp.service
    fi
  "

  msg_info "Esperando a que Bender responda…"
  if ! pct exec "$CTID" -- bash -c 'touch /opt/bender/data/.write-test && rm -f /opt/bender/data/.write-test' 2>/dev/null; then
    msg_warn "El data dir no es escribible como bender; reintentando chown desde dentro…"
    pct exec "$CTID" -- bash -c 'mkdir -p /opt/bender/data; chown -R bender:bender /opt/bender/data 2>/dev/null || true; chmod 755 /opt/bender/data || true' || true
    pct exec "$CTID" -- bash -c 'systemctl restart bender.service' || true
  fi
  pct exec "$CTID" -- bash -c '
    for i in $(seq 1 40); do
      curl -fsS http://127.0.0.1:8000/healthz >/dev/null 2>&1 && { echo OK; exit 0; }
      sleep 3
    done
    echo "Bender no respondió a /healthz" >&2
    journalctl -u bender -n 40 --no-pager || true
    exit 1
  ' >/dev/null
  msg_ok "Bender responde a /healthz"

  local ip
  ip="$(ct_ip)"
  echo
  msg_ok "=============================="
  msg_ok " Bender desplegado (nativo)"
  msg_ok "=============================="
  msg_ok " Web:    http://${ip:-<ip del CT>}:8000"
  msg_ok " MCP:    http://${ip:-<ip del CT>}:8001"
  msg_ok " Datos:  $DATA_DIR_HOST (host) -> $DATA_DIR_CT (CT)"
  msg_ok " Logs:   $0 logs"
  msg_ok " Credenciales admin y token MCP en $INSTALL_DIR/.env (dentro del CT)"
  echo
}

# ----------------------------------------------------------------------------
# Subcomandos
# ----------------------------------------------------------------------------
usage() {
  cat <<'EOF'
Uso: bender-pct.sh <subcomando> [--env FILE] [-y|--force]

  create     Crea el CT (con bind mount de datos) y despliega Bender nativo.
  recreate   Destruye el CT (conserva los datos del host) y lo recrea + despliega.
  deploy     (Re)instala la app dentro del CT: código, venv, Chromium, motor
             TinyASR y systemd.
  start      Arranca el CT y los servicios.
  stop       Para los servicios y apaga el CT.
  restart    Reinicia los servicios (y el CT si está parado).
  status     Estado del CT, servicios y healthz.
  logs       Últimos 100 líneas del journal de Bender.
  update     git pull + reinstall de dependencias + reinicio.
  backup     Tar de $BENDER_DATA_DIR (host) a /opt/bender-backups/.
  destroy    Borra el CT (los datos del host se conservan).

Variables: BENDER_CTID, BENDER_HOSTNAME, BENDER_STORAGE, BENDER_TEMPLATE,
BENDER_CORES, BENDER_MEMORY, BENDER_SWAP, BENDER_DISK_GB, BENDER_BRIDGE,
BENDER_REPO_URL, BENDER_GIT_TOKEN, BENDER_DATA_DIR, BENDER_ENV_FILE.
EOF
}

do_start() {
  ensure_running
  pct exec "$CTID" -- bash -c "systemctl start bender.service"
  pct exec "$CTID" -- bash -c "[[ -f /etc/systemd/system/bender-mcp.service ]] && systemctl start bender-mcp.service || true"
  msg_ok "Servicios arrancados"
}

do_stop() {
  ensure_running
  pct exec "$CTID" -- bash -c "systemctl stop bender.service || true"
  pct exec "$CTID" -- bash -c "systemctl stop bender-mcp.service || true"
  pct stop "$CTID"
  msg_ok "CT $CTID parado"
}

do_restart() {
  ensure_running
  pct exec "$CTID" -- bash -c "systemctl restart bender.service"
  pct exec "$CTID" -- bash -c "[[ -f /etc/systemd/system/bender-mcp.service ]] && systemctl restart bender-mcp.service || true"
  msg_ok "Servicios reiniciados"
}

do_logs() {
  ensure_running
  pct exec "$CTID" -- bash -c "journalctl -u bender -n 100 --no-pager"
}

do_status() {
  need_pct
  if ! ct_exists; then echo "CT $CTID: no existe"; exit 1; fi
  pct status "$CTID"
  pct exec "$CTID" -- bash -c '
    echo "--- systemd ---"
    systemctl is-active bender.service 2>/dev/null || true
    systemctl is-active bender-mcp.service 2>/dev/null || true
    echo "--- healthz ---"
    curl -fsS -m 5 http://127.0.0.1:8000/healthz || echo "(sin respuesta)"
    echo
  ' || true
}

do_update() {
  ensure_running
  local auth_url
  auth_url="$(repo_url_auth)"
  msg_info "Actualizando código…"
  pct exec "$CTID" -- bash -c "
    set -e
    git -C $INSTALL_DIR remote set-url origin '$auth_url' 2>/dev/null || true
    git -C $INSTALL_DIR fetch --depth 1 origin main
    git -C $INSTALL_DIR reset --hard origin/main
    $INSTALL_DIR/.venv/bin/pip install --no-cache-dir $INSTALL_DIR >/dev/null
    systemctl restart bender.service
    [[ -f /etc/systemd/system/bender-mcp.service ]] && systemctl restart bender-mcp.service || true
  "
  msg_ok "Bender actualizado"
}

do_backup() {
  ensure_running
  local dest="/opt/bender-backups/bender-data-$(date +%Y%m%d-%H%M%S).tar.gz"
  mkdir -p /opt/bender-backups
  tar -czf "$dest" -C "$DATA_DIR_HOST" .
  msg_ok "Backup creado en $dest ($(du -h "$dest" | cut -f1))"
}

do_destroy() {
  need_root; need_pct
  ct_exists || die "el CT $CTID no existe"
  if [[ "${FORCE:-0}" != "1" ]]; then
    read -r -p "¿Destruir el CT $CTID? Los datos de $DATA_DIR_HOST se conservan [y/N] " ans
    [[ "$ans" == "y" || "$ans" == "Y" ]] || die "cancelado"
  fi
  pct shutdown "$CTID" 2>/dev/null || true
  sleep 5
  pct destroy "$CTID" --purge 2>/dev/null || pct destroy "$CTID"
  msg_ok "CT $CTID destruido"
}

# ----------------------------------------------------------------------------
# recreate: destruye el CT (conservando $DATA_DIR_HOST) y lo vuelve a crear
# ----------------------------------------------------------------------------
do_recreate() {
  need_root; need_pct
  if ct_exists; then
    msg_warn "Recreando CT $CTID (los datos de $DATA_DIR_HOST se conservan)…"
    do_destroy
  fi
  do_create
  do_deploy
}

FORCE=0
# Extraer flags comunes (--env FILE, -y/--force) de cualquier subcomando
ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)        ENV_FILE="$2"; shift 2 ;;
    -y|--force)   FORCE=1; shift ;;
    *)            ARGS+=("$1"); shift ;;
  esac
done
set -- "${ARGS[@]}"

case "${1:-}" in
  create)    show_banner; do_create; do_deploy ;;
  recreate)  show_banner; do_recreate ;;
  deploy)    show_banner; do_deploy ;;
  start)    do_start ;;
  stop)     do_stop ;;
  restart)  do_restart ;;
  status)   do_status ;;
  logs)     do_logs ;;
  update)   do_update ;;
  backup)   do_backup ;;
  destroy)  do_destroy ;;
  ""|-h|--help|help) usage ;;
  *) usage; die "subcomando desconocido: $1" ;;
esac
