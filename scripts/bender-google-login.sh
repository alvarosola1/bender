#!/usr/bin/env bash
# Login de Google para el perfil persistente de Bender (UNA sola vez).
#
# Abre el Chromium del perfil (headful bajo Xvfb + VNC) para que Álvaro
# inicie sesión con su cuenta Google. Después, los workers usan
# data/browser-profile y Meet/Teams tratan al bot como participante firmado:
# Meet deja de servir el dead-end "You can't join this video call" al
# invitado anónimo (bot-check) y no hay knock ni sala de espera.
#
# Uso (en el host Proxmox):
#   pct exec 120 -- bash /opt/bender/scripts/bender-google-login.sh
# Conectar: cualquier cliente VNC a <IP-del-CT>:5900 (sin contraseña).
# La IP se imprime al final.
set -euo pipefail

PROFILE=/opt/bender/data/browser-profile
CHROME=$(ls -d /opt/ms-playwright/chromium-*/chrome-linux64/chrome 2>/dev/null | head -1)
if [ -z "$CHROME" ]; then
    echo "No hay Chromium de Playwright en /opt/ms-playwright" >&2
    exit 1
fi
mkdir -p "$PROFILE"

if ! command -v Xvfb >/dev/null 2>&1 || ! command -v x11vnc >/dev/null 2>&1; then
    echo "Instalando xvfb + x11vnc…"
    apt-get update -qq && apt-get install -y -qq xvfb x11vnc
fi

if ! pgrep -f "Xvfb :99" >/dev/null 2>&1; then
    Xvfb :99 -screen 0 1280x800x24 &
    sleep 2
fi
export DISPLAY=:99

if ! pgrep -f "x11vnc.*-display :99" >/dev/null 2>&1; then
    x11vnc -display :99 -forever -shared -nopw -rfbport 5900 &
    sleep 1
fi

"$CHROME" --user-data-dir="$PROFILE" --no-sandbox --disable-dev-shm-usage \
    --use-fake-device-for-media-stream --use-fake-ui-for-media-stream \
    --no-first-run --start-fullscreen \
    "https://accounts.google.com/signin" &
CHROME_PID=$!

sleep 2
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo "=============================================================="
echo " Login de Google para el perfil de Bender"
echo ""
echo " Conéctate por VNC a:  ${IP:-<IP-del-CT>}:5900  (sin contraseña)"
echo " Inicia sesión con la cuenta de Álvaro y cierra la ventana."
echo ""
echo " A partir de ahí, Bender usará este perfil en cada reunión."
echo " (Para dejar de grabar la sesión VNC: pkill x11vnc)"
echo "=============================================================="
wait "$CHROME_PID"