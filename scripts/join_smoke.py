"""Smoke E2E del botón 'Unirse a la reunión' (URL inválida).

Levanta uvicorn en un puerto libre, entra con Playwright y comprueba que
una URL inválida muestra un mensaje accionable y no un silencio.
Uso: python scripts/join_smoke.py
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def main() -> int:
    # Librerías de Chromium en el entorno del agente, si están disponibles.
    for _p in (os.path.expanduser("~/chromelibs/root/usr/lib/x86_64-linux-gnu"),
               os.path.expanduser("~/chromelibs/root/lib/x86_64-linux-gnu")):
        if os.path.isdir(_p) and _p not in os.environ.get("LD_LIBRARY_PATH", ""):
            os.environ["LD_LIBRARY_PATH"] = _p + os.pathsep + os.environ.get("LD_LIBRARY_PATH", "")
    port = _free_port()
    env = {**os.environ, "DATA_DIR": tempfile.mkdtemp(), "ADMIN_USER": "admin",
           "ADMIN_PASSWORD": "secret123", "WHISPER_URL": "http://x", "LLM_BASE_URL": "http://y/v1",
           "PORT": str(port), "PYTHONPATH": "."}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(30):
            try:
                if urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2).status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("healthz no respondió"); return 1
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/login")
            page.fill('input[name="username"]', "admin")
            page.fill('input[name="password"]', "secret123")
            page.click('button[type="submit"], button:has-text("Entrar"), form button')
            page.wait_for_selector('text=Unirse a la reunión', timeout=10000)
            page.fill("#url", "https://meet.google.com/")
            page.click("#joinBtn")
            page.wait_for_selector("#joinError:not([style*='display: none'])", timeout=10000)
            text = page.inner_text("#joinError")
            assert "enlace" in text.lower() or "válido" in text.lower(), text
            print(f"OK: mensaje de error mostrado: {text!r}")
            browser.close()
        return 0
    finally:
        proc.terminate()
        try: proc.wait(timeout=5)
        except Exception: proc.kill()

if __name__ == "__main__":
    raise SystemExit(main())
