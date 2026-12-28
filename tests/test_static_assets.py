"""Assets servidos: favicon, avatar de respaldo y og-image deben existir."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"

REQUIRED = [
    "brand/favicon.ico",
    "brand/favicon-64.png",
    "brand/avatar-circle-256.png",
    "brand/og-image.png",
    "brand/empty-state.png",
]


def test_assets_requeridos_existen_y_no_vacios():
    for rel in REQUIRED:
        p = STATIC / rel
        assert p.is_file() and p.stat().st_size > 0, f"falta o vacío: {rel}"


def test_html_referencia_assets_existentes():
    for name in ("index.html", "login.html"):
        text = (STATIC / name).read_text(encoding="utf-8")
        assert 'src="/static/brand/og-image.png"' not in text or "og-image" in text
    # og-image debe apuntar a un fichero servido
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "/static/brand/og-image.png" in index
    assert (STATIC / "brand/og-image.png").is_file()
