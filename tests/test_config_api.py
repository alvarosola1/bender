import os
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["ADMIN_USER"] = "admin"
    os.environ["ADMIN_PASSWORD"] = "secret123"
    from app.main import app
    c = TestClient(app, follow_redirects=False)
    r = c.post("/login", data={"username": "admin", "password": "secret123"})
    assert r.status_code == 303
    return c

def test_config_get_y_put(client):
    r = client.get("/config"); assert r.status_code == 200
    vals = {e["key"]: e for e in r.json()["values"]}
    assert "PORT" in vals and vals["PORT"]["default"] == 8000
    r = client.put("/config", json={"values": {"PORT": 8002, "MEET_ENABLED": False}})
    assert r.status_code == 200
    r = client.get("/config"); vals = {e["key"]: e for e in r.json()["values"]}
    assert vals["PORT"]["value"] == 8002 and vals["PORT"]["source"] == "ui"
    assert vals["MEET_ENABLED"]["value"] is False

def test_config_delete_override(client):
    assert client.put("/config", json={"values": {"PORT": 8003}}).status_code == 200
    assert client.delete("/config/PORT").status_code == 200
    vals = {e["key"]: e for e in client.get("/config").json()["values"]}
    assert vals["PORT"]["value"] == 8000 and vals["PORT"]["source"] != "ui"
    assert client.delete("/config/NO_EXISTE").status_code == 404
