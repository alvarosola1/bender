import os
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "secret123"
os.environ["WHISPER_URL"] = "http://whisper:8080"
os.environ["LLM_BASE_URL"] = "http://llm:8000/v1"
from fastapi.testclient import TestClient

from app.main import app

c = TestClient(app, follow_redirects=False)
assert c.get("/api/settings").status_code == 401
r = c.post("/login", data={"username": "admin", "password": "secret123"})
assert r.status_code == 303
s = c.get("/api/settings"); assert s.status_code == 200
assert s.json()["whisper_api_key_set"] is False and "whisper_api_key" not in s.json()
r = c.put("/api/settings", json={"bot_display_name": "Bender2", "whisper_model": "tiny", "llm_api_key": "k1"})
assert r.status_code == 200 and r.json()["bot_display_name"] == "Bender2"
s2 = c.get("/api/settings"); assert s2.json()["llm_api_key_set"] is True
r = c.post("/api/password", json={"current_password": "secret123", "new_password": "newsecret"})
assert r.status_code == 200
print("tests ok")
