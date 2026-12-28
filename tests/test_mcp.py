import json
import os
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp()
from pathlib import Path

from app import db
from app.mcp_server import (
    get_meeting,
    get_meeting_transcript,
    list_meetings,
    search_meetings,
)

db.init_db(Path(os.environ["DATA_DIR"]))
mid = db.insert_pending(Path(os.environ["DATA_DIR"]), "meet", "https://meet.google.com/abc-defg-hij", "Bender")
db.update_meeting(Path(os.environ["DATA_DIR"]), mid, title="Reunión de prueba", status="done",
    transcript_text="Hablamos de la reunión y de ñandú.",
    summary=json.dumps({"title": "Reunión de prueba", "participants": [], "key_points": [], "decisions": [], "action_items": []}, ensure_ascii=False), language="es")
assert list_meetings()
assert get_meeting(mid)["summary"]["title"] == "Reunión de prueba"
assert "reunión" in get_meeting_transcript(mid)["transcript"]
assert search_meetings("reunion")
assert search_meetings("nandu")
print("test_mcp ok")
