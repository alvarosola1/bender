"""CLI de captura: registra la reunión y lanza el worker sin bloquear."""
import json
import subprocess
import sys
from pathlib import Path

from . import db
from .config import get_settings
from .providers import detect_provider


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("uso: python -m app.capture <url>", file=sys.stderr)
        return 2
    url = argv[0]
    settings = get_settings()
    provider = detect_provider(url)
    if provider is None:
        print(json.dumps({"error": "invalid_url"}))
        return 400
    if provider == "meet" and not settings.meet_enabled:
        print(json.dumps({"error": "invalid_url"}))
        return 400
    if provider == "teams" and not settings.teams_enabled:
        print(json.dumps({"error": "invalid_url"}))
        return 400
    meeting_id = db.insert_pending(settings.data_dir, provider, url, settings.bot_display_name)
    subprocess.Popen(
        [sys.executable, "-m", "app.worker", str(meeting_id), url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True, cwd=str(Path(__file__).resolve().parent.parent),
    )
    print(json.dumps({"id": meeting_id, "status": "pending", "provider": provider}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
