"""Consumidor de jobs (poller) y recuperación de meetings huérfanos."""
import tempfile
from pathlib import Path

from app import db
from app.main import _process_job_files


def test_process_job_files_procesa_y_borra(monkeypatch):
    calls = []
    monkeypatch.setattr("app.main.pipeline.process_meeting", lambda mid, s: calls.append(mid) or {"id": mid})
    jobs = Path(tempfile.mkdtemp())
    (jobs / "3.json").write_text("{}")
    (jobs / "x.json").write_text("{}")  # stem no numérico → se ignora
    n = _process_job_files(jobs, object())
    assert n == 1
    assert calls == [3]
    assert not (jobs / "3.json").exists()
    assert (jobs / "x.json").exists()  # el no-numérico queda quieto


def test_process_job_files_sigue_si_falla(monkeypatch):
    def boom(mid, s):
        raise RuntimeError("stt caído")
    monkeypatch.setattr("app.main.pipeline.process_meeting", boom)
    jobs = Path(tempfile.mkdtemp())
    (jobs / "7.json").write_text("{}")
    n = _process_job_files(jobs, object())
    assert n == 1  # se borra igual (el error queda en el log/BD del pipeline)
    assert not (jobs / "7.json").exists()


def test_mark_orphans_error_pasa_pending_y_processing_a_error():
    data_dir = Path(tempfile.mkdtemp())
    m1 = db.insert_pending(data_dir, "meet", "https://meet.google.com/abc-defg-hij", "Bender")
    m2 = db.insert_pending(data_dir, "teams", "https://teams.microsoft.com/meet/123", "Bender")
    m3 = db.insert_pending(data_dir, "meet", "https://meet.google.com/xyz-uvwx-uvw", "Bender")
    db.update_meeting(data_dir, m2, status="processing")
    db.update_meeting(data_dir, m3, status="done")
    n = db.mark_orphans_error(data_dir, "Interrumpida: reinicio")
    assert n == 2
    assert db.get_meeting(data_dir, m1)["status"] == "error"
    assert db.get_meeting(data_dir, m2)["status"] == "error"
    assert db.get_meeting(data_dir, m3)["status"] == "done"  # intacto