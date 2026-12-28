"""Tests unitarios del módulo de captura."""
from pathlib import Path

from app import db
from app.providers import detect_provider, parse_meeting_metadata


def test_detect_provider():
    assert detect_provider("https://meet.google.com/abc-defg-hij") == "meet"
    assert detect_provider("https://teams.microsoft.com/l/meetup-join/xyz") == "teams"
    assert detect_provider("https://teams.live.com/v2/meet/xyz") == "teams"
    assert detect_provider("https://example.com") is None
    assert detect_provider("not-a-url") is None
    assert detect_provider("") is None


def test_parse_metadata():
    m = parse_meeting_metadata("https://meet.google.com/abc-defg-hij")
    assert m["provider"] == "meet" and m["code"] == "abc-defg-hij" and m["valid"]
    m = parse_meeting_metadata("https://teams.microsoft.com/l/meetup-join/abc123")
    assert m["provider"] == "teams" and m["teams_id"] == "abc123"
    assert not parse_meeting_metadata("https://zoom.us/j/1")["valid"]


def test_db_roundtrip(tmp_path):
    db.init_db(tmp_path)
    mid = db.insert_pending(tmp_path, "meet", "https://meet.google.com/abc-defg-hij", "Bender")
    assert mid > 0
    import sqlite3
    row = sqlite3.connect(Path(tmp_path) / "bender.db").execute(
        "SELECT provider,status,bot_display_name FROM meetings WHERE id=?", (mid,)).fetchone()
    assert row == ("meet", "pending", "Bender")
