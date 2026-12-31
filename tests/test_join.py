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


# --- _join: knock loop con reintentos y callejón sin salida ---
from app.worker import _dead_end_reason, _join


class _Ctx:
    """Contexto mínimo para _wipe_guest_state."""
    def __init__(self): self.cleared = 0
    async def clear_cookies(self): self.cleared += 1
    async def clear_permissions(self): pass


class _LobbyPage:
    """Página que muestra el lobby 'Ask to join' a los N primeros polls."""

    def __init__(self, ready_after: int = 2): self.polls = 0; self.ready_after = ready_after; self.clicked = []
    async def goto(self, url, **kw): pass
    async def content(self):
        self.polls += 1
        if self.polls >= self.ready_after:
            return "<html>Getting ready... <button>Ask to join</button></html>"
        return "<html>Loading…</html>"
    def get_by_role(self, role, name=None):
        outer = self
        class L:
            @property
            def first(self): return self
            async def click(self, timeout=None):
                if outer.polls >= outer.ready_after:
                    outer.clicked.append(name); return
                raise TimeoutError("no button yet")
        return L()

    def locator(self, sel):
        return self.get_by_role("button", name="x")


class _DeadEndPage:
    """Sala sin anfitrión: Meet muestra 'You can't join this video call'."""

    def __init__(self): self.gotos = 0
    async def goto(self, url, **kw): self.gotos += 1
    async def content(self):
        return "<html><h1>You can't join this video call</h1><div>Returning to home screen</div></html>"
    def get_by_role(self, role, name=None):
        class L:
            @property
            def first(self): return self
            async def click(self, timeout=None): raise TimeoutError("no button")
        return L()

    def locator(self, sel):
        return self.get_by_role("button", name="x")


def test_dead_end_reason_detecta_sala_sin_anfitron():
    assert asyncio.run(_dead_end_reason(_DeadEndPage())) == "you can't join this video call"


def test_dead_end_reason_none_en_lobby():
    page = _LobbyPage(ready_after=99)
    assert asyncio.run(_dead_end_reason(page)) is None


def test_join_espera_activa_al_lobby():
    """El lobby tarda 2 polls en aparecer: el bucle activo lo caza sin sleep fijo."""
    page = _LobbyPage(ready_after=2)
    ctx = _Ctx()
    async def run():
        orig_is_joined = _join.__globals__["_is_joined"]
        async def fake_is_joined(p):
            return p.clicked != []
        _join.__globals__["_is_joined"] = fake_is_joined
        try:
            await _join(page, ctx, "https://meet.google.com/abc-defg-hij", "Bender", ("Ask to join", "Join now"))
        finally:
            _join.__globals__["_is_joined"] = orig_is_joined
    asyncio.run(run())
    # El bucle de join ahora despeja primero el dialog de permisos
    # ("Permitir micrófono y cámara") → lo primero en clicked es ese; el
    # CTA viene después.
    assert "Ask to join" in page.clicked  # seguido del click de cámara-off


# --- _participant_count + salida automática cuando el bot se queda solo ---
from app.worker import _participant_count, _wait_for_end as _wfe


class _CountPage:
    async def content(self):
        return "<html>En esta reunión (2) — Bender</html>"
    async def evaluate(self, expr):
        return "En esta reunión (2) — Bender"


def test_participant_count_extrae_el_numero():
    assert asyncio.run(_participant_count(_CountPage())) == 2


class _SoloPage:
    """Llamada en curso con 1 participante (solo el bot) y botón de salir."""

    def __init__(self): self.left = False
    def is_closed(self): return False
    async def content(self):
        if self.left:
            return "<html>Call has ended</html>"
        return "<html>in call — Participantes 1</html>"
    async def evaluate(self, expr):
        if self.left:
            return "Call has ended"
        return "in call — Participantes 1"
    def get_by_role(self, role, name=None):
        outer = self
        class L:
            @property
            def first(self): return self
            async def click(self, timeout=None):
                if name == "Leave call":
                    outer.left = True
        return L()
    def locator(self, sel):
        return self.get_by_role("button", name="x")


def test_solo_leave_sale_cuando_esta_solo():
    import app.worker as w
    orig = w._SOLO_CHECK_SECONDS
    w._SOLO_CHECK_SECONDS = 0.01
    try:
        page = _SoloPage()
        assert asyncio.run(_wfe(page, timeout_seconds=5, poll_seconds=0.01)) is True
        assert page.left
    finally:
        w._SOLO_CHECK_SECONDS = orig


# --- _is_joined: falsos positivos del preview/prompt de Meet (reunión 18) --
from app.worker import _is_joined


class _PromptPage:
    """Preview de Meet: barra de controles + prompt de medios, SIN haber entrado."""
    async def content(self):
        return ("<html>Turn off microphone (ctrl + d) | Turn off camera (ctrl + e) | "
                "Permission needed | Do you want people to see and hear you in the meeting? | "
                "Allow microphone and camera</html>")


class _RealJoinedPage:
    async def content(self):
        return "<html>in call | Leave call | Participantes 2</html>"


def test_is_joined_no_confunde_prompt_con_entrada():
    assert asyncio.run(_is_joined(_PromptPage())) is False
    assert asyncio.run(_is_joined(_RealJoinedPage())) is True


# --- fuera de la llamada (reunión 21: el anfitrión echó al bot) ------------
class _RemovedPage:
    """Sin controles de llamada, sin contador y sin sala de espera."""
    def __init__(self): self.left = False
    def is_closed(self): return False
    async def content(self):
        if self.left:
            return "<html>Call has ended</html>"
        return "<html>Removed from the call by the host | Return to meeting</html>"
    def get_by_role(self, role, name=None):
        outer = self
        class L:
            @property
            def first(self): return self
            async def click(self, timeout=None):
                if name == "Leave call":
                    outer.left = True
        return L()
    def locator(self, sel):
        return self.get_by_role("button", name="x")


def test_out_of_call_finaliza():
    import app.worker as w
    orig = w._SOLO_CHECK_SECONDS
    w._SOLO_CHECK_SECONDS = 0.01
    try:
        page = _RemovedPage()
        assert asyncio.run(_wfe(page, timeout_seconds=5, poll_seconds=0.01)) is True
        assert page.left
    finally:
        w._SOLO_CHECK_SECONDS = orig


def test_media_polish_done_detecta_estado_turn_on():
    from app.worker import _media_polish_done

    class P:
        async def content(self):
            return "<html>Turn on camera | Turn on microphone</html>"
    assert asyncio.run(_media_polish_done(P())) is True


def test_join_reknockea_en_dead_end():
    """Dead-end persistente: 3 knocks con wipe de identidad entre cada uno."""
    page = _DeadEndPage()
    ctx = _Ctx()
    with pytest.raises(RuntimeError, match="3 intentos"):
        asyncio.run(_join(page, ctx, "https://meet.google.com/abc-defg-hij", "Bender", ("Ask to join",), max_knocks=3))
    assert page.gotos == 3
    assert ctx.cleared == 2  # wipe antes del knock 2 y del 3
