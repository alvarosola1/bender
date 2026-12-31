"""Carga y validación de la configuración de Bender.

Precedencia (de menor a mayor): defaults del esquema < archivo de
configuración (JSON o YAML) < variables de entorno < overrides de la UI
(tabla `settings` de SQLite, clave = nombre de variable de entorno).
Valores inválidos en env/archivo se ignoran y se usa el siguiente nivel.
"""
import hashlib
import json
import logging
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .config_schema import FIELDS_BY_KEY, SCHEMA, ConfigField
from .paths import db_path, resolve_data_dir

log = logging.getLogger("bender.config")


def _bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    return str(v).strip().lower() in {"true", "1", "yes", "on"}


def _parse_value(field: ConfigField, raw):
    if raw is None:
        return (None, f"{field.key} no puede ser nulo")
    if field.type == "bool":
        if isinstance(raw, str) and raw.strip().lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            return None, f"{field.key} debe ser un booleano (true/false)"
        return _bool(raw), None
    if field.type == "int":
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            return None, f"{field.key} debe ser un número entero"
        try:
            v = int(raw) if not isinstance(raw, str) else int(raw.strip())
        except (TypeError, ValueError):
            return None, f"{field.key} debe ser un número entero"
        if isinstance(raw, float) and raw != int(raw):
            return None, f"{field.key} debe ser un número entero"
        if field.min_value is not None and v < field.min_value:
            return None, f"{field.key} debe ser al menos {field.min_value}"
        if field.max_value is not None and v > field.max_value:
            return None, f"{field.key} debe ser como máximo {field.max_value}"
        return v, None
    if field.type == "float":
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            return None, f"{field.key} debe ser un número"
        try:
            v = float(raw)
        except (TypeError, ValueError):
            return None, f"{field.key} debe ser un número"
        if field.min_value is not None and v < field.min_value:
            return None, f"{field.key} debe ser al menos {field.min_value}"
        if field.max_value is not None and v > field.max_value:
            return None, f"{field.key} debe ser como máximo {field.max_value}"
        return v, None
    if not isinstance(raw, str):
        return None, f"{field.key} debe ser texto"
    v = raw.strip()
    if not v and not field.allow_empty:
        return None, f"{field.key} no puede estar vacío"
    if field.max_length is not None and len(v) > field.max_length:
        return None, f"{field.key} supera los {field.max_length} caracteres"
    if field.type == "enum" and field.enum and v not in field.enum:
        return None, f"{field.key} debe ser uno de: {', '.join(field.enum)}"
    if field.type == "url" and v:
        p = urlparse(v)
        if p.scheme not in {"http", "https"} or not p.hostname:
            return None, f"{field.key} debe ser una URL http(s) válida"
    return v, None


def validate_values(values: dict) -> tuple[dict, list[str]]:
    coerced, errors = {}, []
    for key, raw in values.items():
        field = FIELDS_BY_KEY.get(key)
        if field is None:
            errors.append(f"{key}: clave desconocida")
            continue
        v, err = _parse_value(field, raw)
        if err:
            errors.append(err)
        else:
            coerced[key] = v
    return coerced, errors


def _load_file_values(data_dir: Path) -> dict:
    candidates = []
    explicit = os.getenv("BENDER_CONFIG_FILE")
    if explicit:
        candidates.append(Path(explicit))
    candidates += [Path("config.json"), Path("config.yaml"), Path("config.yml"), data_dir / "config.json", data_dir / "config.yaml", data_dir / "config.yml"]
    for path in candidates:
        try:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            if path.suffix.lower() == ".json":
                data = json.loads(text)
            else:
                import yaml
                data = yaml.safe_load(text)
            if isinstance(data, dict):
                log.info("configuración de archivo cargada desde %s", path)
                return {k: v for k, v in data.items() if isinstance(k, str)}
        except Exception as exc:
            log.warning("no se pudo leer el archivo de configuración %s: %s", path, exc)
            continue
    return {}


def _load_overrides(data_dir: Path) -> dict[str, str]:
    try:
        resolved = resolve_data_dir(data_dir)
        db_file = resolved / "bender.db"
        if not db_file.exists():
            return {}
        with sqlite3.connect(db_file) as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {k: v for k, v in rows if isinstance(k, str) and isinstance(v, str)}
    except Exception:
        return {}


@dataclass(frozen=True)
class Settings:
    bot_display_name: str = "Bender"
    bot_avatar_path: Path | None = None
    data_dir: Path = Path("/data")
    tz: str = "Europe/Madrid"
    max_meeting_minutes: int = 240
    meet_enabled: bool = True
    teams_enabled: bool = True
    default_provider: str = "meet"
    whisper_url: str = ""
    whisper_model: str = ""
    whisper_api_key: str = ""
    whisper_language: str = "auto"
    whisper_chunk_seconds: int = 1500
    stt_backend: str = "whisper"
    tinyasr_cli: str = "/opt/bender/bin/tinyasr_cli"
    tinyasr_models_dir: str = "/opt/bender/models"
    tinyasr_language: str = "es"
    tinyasr_beam: int = 4
    tinyasr_threads: int = 0
    tinyasr_para: bool = True
    tinyasr_timeout_seconds: int = 1800
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""
    llm_temperature: float = 0.2
    llm_max_tokens: int = 1024
    audio_retention_days: int = 7
    port: int = 8000
    admin_user: str = ""
    admin_password: str = ""
    mcp_transport: str = "stdio"
    mcp_port: int = 8001
    mcp_auth_token: str = ""
    mcp_host: str = "localhost"
    record_chunk_seconds: int = 60
    entry_delay_seconds: int = 2
    end_check_timeout_seconds: int = 30
    end_poll_seconds: int = 5
    audio_sink: str = "bender_sink.monitor"
    max_avatar_bytes: int = 1048576
    min_password_length: int = 6
    bender_config_file: str = ""


_ENV_VALUE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand_env_value(raw: str) -> str:
    """Expande patrones ``${VAR}`` / ``${VAR:-default}`` en un valor de entorno.

    Defensivo: si un ``.env`` se escribe con la sintaxis de expansión sin
    expandir (p. ej. generado por un helper que la escapa y systemd
    ``EnvironmentFile`` la toma literal), el valor vuelve a su forma útil.
    """
    if "${" not in raw:
        return raw

    def sub(match: re.Match) -> str:
        var, default = match.group(1), match.group(2)
        env_val = os.environ.get(var)
        if env_val is not None:
            return env_val
        return default if default is not None else ""

    return _ENV_VALUE_RE.sub(sub, raw)


def _resolve_raw(data_dir_hint: Path) -> tuple[dict, dict]:
    values: dict = {}
    sources: dict[str, str] = {}
    for field in SCHEMA:
        if field.default != "":
            values[field.key] = field.default
            sources[field.key] = "default"
    for key, raw in _load_file_values(data_dir_hint).items():
        if key in FIELDS_BY_KEY:
            v, err = _parse_value(FIELDS_BY_KEY[key], raw)
            if not err:
                values[key] = v; sources[key] = "file"
    for field in SCHEMA:
        if field.key in os.environ:
            v, err = _parse_value(field, _expand_env_value(os.environ[field.key]))
            if not err:
                values[field.key] = v; sources[field.key] = "env"
    return values, sources


def get_settings() -> Settings:
    hint = resolve_data_dir()
    values, _ = _resolve_raw(hint)
    overrides = _load_overrides(hint)
    merged = dict(values)
    for key, raw in overrides.items():
        if key == "ADMIN_PASSWORD": continue
        if key in FIELDS_BY_KEY:
            v, err = _parse_value(FIELDS_BY_KEY[key], raw)
            if not err: merged[key] = v
    if overrides.get("admin_password_hash"):
        merged["ADMIN_PASSWORD"] = overrides["admin_password_hash"]
    kwargs: dict = {}
    for field in SCHEMA:
        if field.key in merged: kwargs[field.field] = merged[field.key]
    if not kwargs.get("bot_avatar_path"):
        default_avatar = Path(__file__).resolve().parent / "static" / "avatar.png"
        kwargs["bot_avatar_path"] = default_avatar if default_avatar.exists() else None
    else:
        kwargs["bot_avatar_path"] = Path(kwargs["bot_avatar_path"])
    kwargs["data_dir"] = resolve_data_dir(kwargs.get("data_dir", "/data"))
    return Settings(**kwargs)


def password_hash(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def check_password(password: str, data_dir: Path) -> bool:
    overrides = _load_overrides(Path(data_dir))
    if overrides.get("admin_password_hash"):
        return overrides["admin_password_hash"] == password_hash(password)
    expected = _expand_env_value(os.getenv("ADMIN_PASSWORD") or "")
    return bool(password) and password == expected


def load_effective() -> list[dict]:
    hint = resolve_data_dir()
    values, sources = _resolve_raw(hint)
    overrides = _load_overrides(hint)
    out: list[dict] = []
    for field in SCHEMA:
        source = sources.get(field.key, "default")
        raw_value = values.get(field.key)
        if field.key == "ADMIN_PASSWORD":
            if overrides.get("admin_password_hash"):
                source, is_set = "ui", True
            elif field.key in os.environ:
                source, is_set = "env", bool(os.environ.get(field.key))
            else:
                source, is_set = "default", False
            out.append(_entry(field, "***" if is_set else "", source, is_set)); continue
        if field.key in overrides:
            v, err = _parse_value(field, overrides[field.key])
            if not err: source, raw_value = "ui", v
        if field.secret:
            out.append(_entry(field, "***" if raw_value not in ("", None) else "", source, bool(raw_value)))
        else:
            out.append(_entry(field, raw_value, source, True))
    return out


def _entry(field: ConfigField, value, source: str, is_set: bool) -> dict:
    return {"key": field.key, "field": field.field, "type": field.type, "group": field.group, "description": field.description, "secret": field.secret, "requires_restart": field.requires_restart, "default": field.default, "value": value, "is_set": is_set, "source": source, "enum": list(field.enum) if field.enum else None, "min_value": field.min_value, "max_value": field.max_value, "max_length": field.max_length, "allow_empty": field.allow_empty}


def save_overrides(values: dict, data_dir: Path) -> tuple[dict, list[str]]:
    coerced, errors = validate_values(values)
    if errors: return {}, errors
    pairs: dict[str, str] = {}
    for key, v in coerced.items():
        if key == "ADMIN_PASSWORD": pairs["admin_password_hash"] = password_hash(str(v))
        elif isinstance(v, bool): pairs[key] = "true" if v else "false"
        else: pairs[key] = str(v)
    if pairs:
        with sqlite3.connect(db_path(data_dir)) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            for k, v in pairs.items():
                conn.execute("INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
    return coerced, []
