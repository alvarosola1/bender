"""Grabación con rotación por tramos mediante ffmpeg (segment muxer)."""
import subprocess
from pathlib import Path


class ChunkRecorder:
    def __init__(self, *, meeting_id: int, data_dir: Path, sink: str, chunk_seconds: int = 60):
        self.meeting_id = meeting_id
        self.data_dir = Path(data_dir)
        self.sink = sink
        self.chunk_seconds = max(5, chunk_seconds)
        self.tmp_dir = self.data_dir / "tmp" / f"rec-{meeting_id}"
        self.final = self.data_dir / "audio" / f"{meeting_id}.ogg"
        self._proc: subprocess.Popen | None = None

    def start(self) -> None:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.final.parent.mkdir(parents=True, exist_ok=True)
        self._proc = subprocess.Popen(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-f", "pulse", "-i", self.sink,
             "-f", "segment", "-segment_time", str(self.chunk_seconds),
             "-c:a", "libopus", "-ar", "16000", "-ac", "1",
             str(self.tmp_dir / "chunk-%03d.ogg")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def stop_and_finalize(self, timeout: int = 30) -> Path:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=10)
            self._proc = None
        chunks = sorted(self.tmp_dir.glob("chunk-*.ogg"))
        if not chunks:
            self.final.write_bytes(b"")
            return self.final
        concat_list = self.tmp_dir / "concat.txt"
        concat_list.write_text("".join(f"file '{c}'\n" for c in chunks), encoding="utf-8")
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(concat_list), "-c", "copy", str(self.final)],
            check=True, timeout=60,
        )
        return self.final
