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
        return cls(
            bot_display_name=os.getenv("BOT_DISPLAY_NAME", "Bender") or "Bender",
            bot_avatar_path=avatar,
            data_dir=data_dir,
            tz=os.getenv("TZ", "Europe/Madrid") or "Europe/Madrid",
            max_meeting_minutes=max(1, max_minutes),
            meet_enabled=_bool("MEET_ENABLED", True),
            teams_enabled=_bool("TEAMS_ENABLED", True),
        )


def get_settings() -> Settings:
    return Settings.from_env()
