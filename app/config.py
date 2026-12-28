"""Configuración desde variables de entorno (sin valores hardcodeados)."""
import os
from dataclasses import dataclass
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
    # Pipeline (añadidas en t_8f5045b0; los campos anteriores no cambian)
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

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(os.getenv("DATA_DIR", "/data"))
        raw_avatar = os.getenv("BOT_AVATAR_PATH")
        if raw_avatar:
            avatar = Path(raw_avatar)
        else:
            avatar = Path(__file__).resolve().parent / "static" / "avatar.svg"
            if not avatar.exists():
                avatar = None
        try:
            max_minutes = int(os.getenv("MAX_MEETING_MINUTES", "240"))
        except ValueError:
            max_minutes = 240
        def _int(name, default):
            try: return int(os.getenv(name, str(default)))
            except ValueError: return default
        try: _temp = float(os.getenv("LLM_TEMPERATURE", "0.2"))
        except ValueError: _temp = 0.2
        return cls(
            bot_display_name=os.getenv("BOT_DISPLAY_NAME", "Bender") or "Bender",
            bot_avatar_path=avatar,
            data_dir=data_dir,
            tz=os.getenv("TZ", "Europe/Madrid") or "Europe/Madrid",
            max_meeting_minutes=max(1, max_minutes),
            meet_enabled=_bool("MEET_ENABLED", True),
            teams_enabled=_bool("TEAMS_ENABLED", True),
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
    return Settings.from_env()
