from pathlib import Path

from app import config_loader as cl
from app.paths import db_path, resolve_data_dir


def test_resolve_ausente_usa_default(monkeypatch):
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.delenv("BENDER_DATA_DIR", raising=False)
    assert resolve_data_dir() == Path("/data")
    assert resolve_data_dir(ensure=False).is_absolute()


def test_resolve_relativo_es_absoluto(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.delenv("BENDER_DATA_DIR", raising=False)
    resolved = resolve_data_dir("relative-data")
    assert resolved == tmp_path / "relative-data"
    assert resolved.is_absolute()


def test_resolve_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert resolve_data_dir() == tmp_path.resolve()


def test_db_path_crea_directorio(monkeypatch, tmp_path):
    target = tmp_path / "nested" / "data"
    assert db_path(target) == target.resolve() / "bender.db"
    assert target.is_dir()


def test_save_overrides_con_tmp_path_inexistente(monkeypatch, tmp_path):
    target = tmp_path / "no-existe-yet"
    monkeypatch.setenv("DATA_DIR", str(target))
    coerced, errors = cl.save_overrides({"WHISPER_CHUNK_SECONDS": 900}, target)
    assert errors == []
    assert coerced == {"WHISPER_CHUNK_SECONDS": 900}
    assert (target / "bender.db").is_file()
