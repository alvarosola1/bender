import os
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp()
from app import config_loader as cl
from app.config_schema import SCHEMA


def test_schema_cubre_env_vars():
    keys = {f.key for f in SCHEMA}
    for expected in ("ADMIN_USER", "ADMIN_PASSWORD", "WHISPER_URL", "WHISPER_MODEL", "LLM_BASE_URL", "LLM_MODEL", "DATA_DIR", "PORT", "MEET_ENABLED", "DEFAULT_PROVIDER", "MCP_PORT", "AUDIO_RETENTION_DAYS", "TZ"):
        assert expected in keys

def test_validate_ok_y_errores():
    coerced, errors = cl.validate_values({"WHISPER_CHUNK_SECONDS": "600", "MEET_ENABLED": "false", "DEFAULT_PROVIDER": "teams", "PORT": 99999})
    assert errors == ["PORT debe ser como máximo 65535"]
    assert coerced == {"WHISPER_CHUNK_SECONDS": 600, "MEET_ENABLED": False, "DEFAULT_PROVIDER": "teams"}

def test_validate_clave_desconocida_y_tipo():
    _, errors = cl.validate_values({"NO_EXISTE": 1, "LLM_TEMPERATURE": "abc", "WHISPER_URL": "ftp://x"})
    assert len(errors) == 3

def test_precedencia_env_sobre_default(monkeypatch, tmp_path):
    monkeypatch.setenv("BOT_DISPLAY_NAME", "DesdeEnv")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    entries = {e["key"]: e for e in cl.load_effective()}
    assert entries["BOT_DISPLAY_NAME"]["value"] == "DesdeEnv" and entries["BOT_DISPLAY_NAME"]["source"] == "env"

def test_override_ui_gana_a_env(monkeypatch, tmp_path):
    import sqlite3
    monkeypatch.setenv("BOT_DISPLAY_NAME", "DesdeEnv"); monkeypatch.setenv("DATA_DIR", str(tmp_path))
    db = sqlite3.connect(tmp_path / "bender.db")
    db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("INSERT INTO settings VALUES (?,?)", ("BOT_DISPLAY_NAME", "DesdeUI")); db.commit(); db.close()
    entries = {e["key"]: e for e in cl.load_effective()}
    assert entries["BOT_DISPLAY_NAME"]["value"] == "DesdeUI" and entries["BOT_DISPLAY_NAME"]["source"] == "ui"

def test_secretos_enmascarados_y_guardado(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    cl.save_overrides({"LLM_API_KEY": "sk-nueva", "WHISPER_CHUNK_SECONDS": 900}, tmp_path)
    entries = {e["key"]: e for e in cl.load_effective()}
    assert entries["LLM_API_KEY"]["value"] == "***" and entries["LLM_API_KEY"]["is_set"] is True
    assert entries["WHISPER_CHUNK_SECONDS"]["value"] == 900

def test_guardado_invalido_no_persiste(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    coerced, errors = cl.save_overrides({"PORT": 0}, tmp_path)
    assert errors and coerced == {}

def test_expand_env_value(monkeypatch):
    monkeypatch.setenv("MI_VAR", "hola")
    assert cl._expand_env_value("sin variables") == "sin variables"
    assert cl._expand_env_value("${MI_VAR}") == "hola"
    assert cl._expand_env_value("${OTRA:-default}") == "default"
    assert cl._expand_env_value("${MI_VAR:-otro}") == "hola"
    assert cl._expand_env_value("a${MI_VAR}b${OTRA:-c}d") == "a" + "hola" + "b" + "c" + "d"
    assert cl._expand_env_value("${SOLO:-}") == ""

def test_check_password_expande_env_literal(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_PASSWORD", "${BENDER_ADMIN_PASSWORD:-xsz123}")
    assert cl.check_password("xsz123", tmp_path) is True
    assert cl.check_password("wrong", tmp_path) is False
