import os
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "secret123"
os.environ["WHISPER_URL"] = "http://whisper:8080"
os.environ["LLM_BASE_URL"] = "http://llm:8000/v1"

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.providers import detect_provider, is_valid_meeting_url


@pytest.mark.parametrize("url,expected", [
    ("https://meet.google.com/abc-defg-hij", True),
    ("https://meet.google.com/ABC-DEFG-HIJ", False),
    ("https://meet.google.com/", False),
    ("https://meet.google.com", False),
    ("https://meet.google.com/abc-defgh", False),
    ("https://teams.microsoft.com/l/meetup-join/19:abc@x", True),
    ("https://teams.microsoft.com/", False),
    ("https://ejemplo.com/", False),
    ("hola", False),
    ("", False),
])
def test_is_valid_meeting_url(url, expected):
    assert is_valid_meeting_url(url) is expected


def test_detect_provider():
    assert detect_provider("https://meet.google.com/abc-defg-hij") == "meet"
    assert detect_provider("https://teams.microsoft.com/l/x") == "teams"
    assert detect_provider("https://ejemplo.com/") is None


@pytest.fixture()
def client():
    # test_web (script de nivel de módulo) cambia la contraseña en su DATA_DIR;
    # usamos un DATA_DIR propio por test.
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["ADMIN_PASSWORD"] = "secret123"
    c = TestClient(app, follow_redirects=False)
    r = c.post("/login", data={"username": "admin", "password": "secret123"})
    assert r.status_code == 303 and r.headers.get("set-cookie")
    return c


@pytest.mark.parametrize("url", ["https://meet.google.com/", "https://ejemplo.com/", "hola"])
def test_api_jobs_rejects_invalid(client, url):
    r = client.post("/api/jobs", json={"url": url})
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_url"


def test_api_jobs_rejects_empty(client):
    r = client.post("/api/jobs", json={"url": " "})
    assert r.status_code == 400


def test_api_jobs_requires_login():
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    c = TestClient(app, follow_redirects=False)
    assert c.post("/api/jobs", json={"url": "https://meet.google.com/abc-defg-hij"}).status_code == 401


# --- _wait_for_end: espera del fin de la llamada (worker) ---
import asyncio

from app.worker import _wait_for_end


class _MarkerPage:
    def __init__(self): self.calls = 0
    def is_closed(self): return False
    async def content(self):
        self.calls += 1
        return "<html>Call has ended</html>" if self.calls >= 2 else "<html>in call</html>"


class _FailingPage:
    def is_closed(self): return False
    async def content(self): raise RuntimeError("boom")


class _AlivePage:
    def is_closed(self): return False
    async def content(self): return "<html>in call</html>"


def test_wait_for_end_detecta_marcar():
    assert asyncio.run(_wait_for_end(_MarkerPage(), timeout_seconds=10, poll_seconds=0.01)) is True


def test_wait_for_end_grace_agotada_da_por_terminada():
    assert asyncio.run(_wait_for_end(_FailingPage(), timeout_seconds=10, poll_seconds=0.01, grace_seconds=0.05)) is True


def test_wait_for_end_timeout_sin_marcar():
    assert asyncio.run(_wait_for_end(_AlivePage(), timeout_seconds=0.05, poll_seconds=0.01, grace_seconds=0)) is False
