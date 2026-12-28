"""Detección de proveedor y parseo de metadatos de reuniones."""
import re
from urllib.parse import urlparse

Provider = str


def detect_provider(url: str) -> Provider | None:
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if host == "meet.google.com":
        return "meet"
    if host.endswith("teams.microsoft.com") or host.endswith("teams.live.com"):
        return "teams"
    return None


_MEET_CODE = re.compile(r"^([a-z]{3}-[a-z]{4}-[a-z]{3})$")


def is_valid_meeting_url(url: str) -> bool:
    """Exige un enlace concreto de reunión, no solo el dominio."""
    if detect_provider(url) is None:
        return False
    try:
        path = urlparse(url.strip()).path.strip("/")
    except Exception:
        return False
    if not path:
        return False
    if detect_provider(url) == "meet":
        return bool(_MEET_CODE.match(path.split("/")[0]))
    parts = [p for p in path.split("/") if p]
    if "meetup-join" in parts:
        idx = parts.index("meetup-join")
        return idx + 1 < len(parts) and bool(parts[idx + 1])
    return len(parts) >= 2 and len(parts[-1]) >= 3


def parse_meeting_metadata(url: str) -> dict:
    provider = detect_provider(url)
    if provider is None:
        return {"provider": None, "code": None, "teams_id": None, "valid": False}
    path = urlparse(url.strip()).path.strip("/")
    code = None
    teams_id = None
    if provider == "meet":
        first = path.split("/")[0] if path else ""
        if _MEET_CODE.match(first):
            code = first
    else:
        parts = [p for p in path.split("/") if p]
        if "meetup-join" in parts:
            idx = parts.index("meetup-join")
            teams_id = parts[idx + 1] if idx + 1 < len(parts) else None
        elif parts and len(parts[-1]) >= 3:
            teams_id = parts[-1]
    return {"provider": provider, "code": code, "teams_id": teams_id, "valid": True}
