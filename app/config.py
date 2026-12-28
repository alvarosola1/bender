"""Configuración desde variables de entorno, con sobrescritura en caliente en SQLite.

Las variables se leen al arrancar; los cambios guardados vía PUT /api/settings
se leen de la tabla `settings` (clave-valor) en cada llamada a get_settings(),
de modo que se aplican sin reiniciar.
"""
import hashlib
import os
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"true", "1", "yes"}


@dataclass(frozen=True)
class Settings:
    bot_display_name: str
    bot_avatar_path: Path | None
    data_dir: Path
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
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""
    llm_temperature: float = 0.2
    llm_max_tokens: int = 1024
    audio_retention_days: int = 7
    port: int = 8000
    admin_user: str = ""
    admin_password: str = ""


def _load_overrides(data_dir: Path) -> dict[str, str]:
    try:
        db_file = Path(data_dir) / "bender.db"
        if not db_file.exists():
            return {}
        with sqlite3.connect(db_file) as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {k: v for k, v in rows}
    except Exception:
        return {}


def _apply_overrides(base: Settings) -> Settings:
    overrides = _load_overrides(base.data_dir)
    if not overrides:
        return base
    changes: dict = {}
    if overrides.get("whisper_url"):
        changes["whisper_url"] = overrides["whisper_url"].rstrip("/")
    if overrides.get("whisper_model"):
        changes["whisper_model"] = overrides["whisper_model"]
    if overrides.get("whisper_api_key"):
        changes["whisper_api_key"] = overrides["whisper_api_key"]
    if overrides.get("whisper_language"):
        changes["whisper_language"] = overrides["whisper_language"]
    if overrides.get("llm_base_url"):
        changes["llm_base_url"] = overrides["llm_base_url"].rstrip("/")
    if overrides.get("llm_model"):
        changes["llm_model"] = overrides["llm_model"]
    if overrides.get("llm_api_key"):
        changes["llm_api_key"] = overrides["llm_api_key"]
    if overrides.get("bot_display_name"):
        changes["bot_display_name"] = overrides["bot_display_name"]
    if "meet_enabled" in overrides:
        changes["meet_enabled"] = overrides["meet_enabled"] == "true"
    if "teams_enabled" in overrides:
        changes["teams_enabled"] = overrides["teams_enabled"] == "true"
    if overrides.get("default_provider") in {"meet", "teams"}:
        changes["default_provider"] = overrides["default_provider"]
    if overrides.get("tz"):
        changes["tz"] = overrides["tz"]
    try:
        if overrides.get("audio_retention_days"):
            changes["audio_retention_days"] = max(1, int(overrides["audio_retention_days"]))
    except ValueError:
        pass
    if overrides.get("admin_password_hash"):
        changes["admin_password"] = overrides["admin_password_hash"]
    return replace(base, **changes) if changes else base


def _from_env() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", "/data"))
    raw_avatar = os.getenv("BOT_AVATAR_PATH")
    if raw_avatar:
        avatar = Path(raw_avatar)
    else:
        avatar = Path(__file__).resolve().parent / "static" / "avatar.png"
        if not avatar.exists():
            avatar = None
    try:
        max_minutes = int(os.getenv("MAX_MEETING_MINUTES", "240"))
    except ValueError:
        max_minutes = 240

    def _int(name, default):
        try:
            return int(os.getenv(name, str(default)))
        except ValueError:
            return default

    try:
        _temp = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    except ValueError:
        _temp = 0.2
    return Settings(
        bot_display_name=os.getenv("BOT_DISPLAY_NAME", "Bender") or "Bender",
        bot_avatar_path=avatar,
        data_dir=data_dir,
        tz=os.getenv("TZ", "Europe/Madrid") or "Europe/Madrid",
        max_meeting_minutes=max(1, max_minutes),
        meet_enabled=_bool("MEET_ENABLED", True),
        teams_enabled=_bool("TEAMS_ENABLED", True),
        default_provider=os.getenv("DEFAULT_PROVIDER", "meet") if os.getenv("DEFAULT_PROVIDER") in {"meet", "teams"} else "meet",
        whisper_url=(os.getenv("WHISPER_URL") or "").rstrip("/"),
        whisper_model=os.getenv("WHISPER_MODEL") or "",
        whisper_api_key=os.getenv("WHISPER_API_KEY") or "",
        whisper_language=os.getenv("WHISPER_LANGUAGE") or "auto",
        whisper_chunk_seconds=max(30, _int("WHISPER_CHUNK_SECONDS", 1500)),
        llm_base_url=(os.getenv("LLM_BASE_URL") or "").rstrip("/"),
        llm_model=os.getenv("LLM_MODEL") or "",
        llm_api_key=os.getenv("LLM_API_KEY") or "",
        llm_temperature=_temp,
        llm_max_tokens=max(1, _int("LLM_MAX_TOKENS", 1024)),
        audio_retention_days=max(1, _int("AUDIO_RETENTION_DAYS", 7)),
        port=_int("PORT", 8000),
        admin_user=os.getenv("ADMIN_USER") or "",
        admin_password=os.getenv("ADMIN_PASSWORD") or "",
    )


def get_settings() -> Settings:
    return _apply_overrides(_from_env())


def password_hash(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def check_password(password: str, data_dir: Path) -> bool:
    overrides = _load_overrides(data_dir)
    if overrides.get("admin_password_hash"):
        return overrides["admin_password_hash"] == password_hash(password)
    return bool(password) and password == (os.getenv("ADMIN_PASSWORD") or "")
