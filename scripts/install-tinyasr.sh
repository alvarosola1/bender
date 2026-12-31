#!/usr/bin/env bash
# install-tinyasr.sh — instala el motor STT TinyASR dentro del despliegue de Bender.
#
# TinyASR (https://github.com/dkaraush/tinyasr, GPLv3+) es una librería Rust
# (Zipformer INT4) con C API. Bender la usa embebida —sin servidor ni red— a
# través de `tinyasr_cli`, un wrapper C (~250 líneas, scripts/tinyasr_cli.c)
# compilado contra libtinyasr.a. El pack de modelos es de ~31 MiB y la RAM de
# trabajo ~75-90 MiB (medido en CT 120: 2 vCPU / 3 GiB, RTF ~0.04-0.16).
#
# Ejecutar como root DENTRO del contenedor de Bender (Ubuntu 24.04 x86_64):
#   bash scripts/install-tinyasr.sh
# o desde el host Proxmox:
#   pct exec 120 -- bash /opt/bender/scripts/install-tinyasr.sh
#
# Deja:
#   /opt/tinyasr-src/repo         fuente tinyasr (clone sparse: src/ + include/)
#   /opt/bender/models/           <PACK>.tzf + silero_vad.onnx + tinypar.tpar + tinylid.bin.gz
#   /opt/bender/bin/tinyasr_cli   ejecutable
#
# Variables opcionales:
#   TINYASR_PACK  pack de idiomas (def. en-es-it-pt; es el que trae Bender)
#   BENDER_DIR    dir de Bender (def. /opt/bender)
#   REPO_DIR      dir del repo bender con scripts/ (def. $BENDER_DIR)
set -euo pipefail

TINYASR_PACK="${TINYASR_PACK:-en-es-it-pt}"
BENDER_DIR="${BENDER_DIR:-/opt/bender}"
REPO_DIR="${REPO_DIR:-$BENDER_DIR}"
SRC_DIR=/opt/tinyasr-src
export DEBIAN_FRONTEND=noninteractive
export RUSTUP_HOME=/opt/rustup CARGO_HOME=/opt/cargo
export PATH=/opt/cargo/bin:$PATH

echo "== 1/6 toolchain =="
if ! command -v gcc >/dev/null 2>&1 || ! command -v git >/dev/null 2>&1 || ! command -v curl >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq build-essential git curl ca-certificates
fi

echo "== 2/6 rust =="
if ! command -v cargo >/dev/null 2>&1; then
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain stable
fi
cargo --version

echo "== 3/6 fuente tinyasr (sparse) =="
if [ ! -d "$SRC_DIR/repo/.git" ]; then
  mkdir -p "$SRC_DIR"
  cd "$SRC_DIR"
  git clone --depth 1 --filter=blob:none --sparse https://github.com/dkaraush/tinyasr.git repo
  cd repo
  git sparse-checkout set src include
fi

echo "== 4/6 modelos (pack $TINYASR_PACK) =="
mkdir -p "$BENDER_DIR/models"
cd "$BENDER_DIR/models"
BASE=https://raw.githubusercontent.com/dkaraush/tinyasr/main/models
for f in "$TINYASR_PACK.tzf.gz" silero_vad.onnx.gz tinypar.tpar.gz tinylid.bin.gz; do
  out="${f%.gz}"
  [ -f "$out" ] || curl -sSL -o "$f" "$BASE/$f"
done
gunzip -kf "$TINYASR_PACK.tzf.gz" silero_vad.onnx.gz tinypar.tpar.gz 2>/dev/null || true
ls -la "$BENDER_DIR/models"

echo "== 5/6 build libtinyasr =="
cd "$SRC_DIR/repo"
cargo build --release --features c-api
ls -la target/release/libtinyasr.a

echo "== 6/6 tinyasr_cli =="
mkdir -p "$BENDER_DIR/bin"
gcc -O2 -o "$BENDER_DIR/bin/tinyasr_cli" "$REPO_DIR/scripts/tinyasr_cli.c" \
  -I"$SRC_DIR/repo/include" "$SRC_DIR/repo/target/release/libtinyasr.a" \
  -lm -lpthread -ldl
"$BENDER_DIR/bin/tinyasr_cli" --help 2>&1 | head -1 || true

echo "INSTALADO. Activación (sin redeploy): STT_BACKEND=tinyasr en .env o UI, y reiniciar bender."
echo "Rollback: STT_BACKEND=whisper + reinicio."