"""Worker: entra a la reunión, graba solo audio y cierra el registro."""
import asyncio, json, logging, sys
from pathlib import Path
from . import db
from .audio import ChunkRecorder
from .config import get_settings
from .providers import detect_provider
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bender.worker")
_END_MARKERS = ("call ended", "you have left", "call has ended", "llamada finalizada", "has ended")
async def _wait_for_end(page, timeout_seconds: int, poll_seconds: float = 5.0) -> bool:
    elapsed = 0.0
    while elapsed < timeout_seconds:
        if page.is_closed(): return True
        try: text = (await page.content()).lower()
        except Exception: return True
        if any(m in text for m in _END_MARKERS): return True
        await asyncio.sleep(poll_seconds); elapsed += poll_seconds
    return False
async def _join(page, url, name, labels, delay):
    await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(delay)
    try:
        field = page.locator('input[aria-label*="name" i], input[placeholder*="name" i]').first
        if await field.count() > 0: await field.fill(name, timeout=5000)
    except Exception: pass
    for label in labels:
        try:
            await page.get_by_role("button", name=label).click(timeout=3000); break
        except Exception: continue
    await asyncio.sleep(delay)
async def join_and_record(meeting_id: int, url: str) -> Path:
    settings = get_settings()
    provider = detect_provider(url)
    if provider is None: raise ValueError(f"URL no reconocida: {url}")
    recorder = ChunkRecorder(meeting_id=meeting_id, data_dir=settings.data_dir, sink=settings.audio_sink, chunk_seconds=settings.record_chunk_seconds)
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--no-sandbox", "--disable-dev-shm-usage"])
        context = await browser.new_context(permissions=[], user_agent="Mozilla/5.0 (X11; Linux x86_64) BenderBot")
        page = await context.new_page()
        try:
            recorder.start()
            db.update_meeting(settings.data_dir, meeting_id, status="processing", started_at=db.now_iso(settings.tz))
            if provider == "meet": await _join(page, url, settings.bot_display_name, ("Ask to join", "Join now"), settings.entry_delay_seconds)
            else: await _join(page, url, settings.bot_display_name, ("Join now", "Join meeting"), settings.entry_delay_seconds)
            ended = await _wait_for_end(page, timeout_seconds=settings.end_check_timeout_seconds, poll_seconds=float(settings.end_poll_seconds))
            log.info("meeting %s ended=%s", meeting_id, ended)
        finally:
            try: await browser.close()
            except Exception: pass
            final = recorder.stop_and_finalize()
    return final
async def _run(meeting_id: int, url: str) -> int:
    settings = get_settings()
    try:
        final = await join_and_record(meeting_id, url)
        db.update_meeting(settings.data_dir, meeting_id, ended_at=db.now_iso(settings.tz), audio_path=str(final), status="processing")
        jobs_dir = settings.data_dir / "jobs"; jobs_dir.mkdir(parents=True, exist_ok=True)
        (jobs_dir / f"{meeting_id}.json").write_text(json.dumps({"meeting_id": meeting_id, "audio_path": str(final)}), encoding="utf-8")
        return 0
    except Exception as exc:
        db.update_meeting(settings.data_dir, meeting_id, status="error", ended_at=db.now_iso(settings.tz), error_message=str(exc)[:500])
        log.exception("meeting %s failed", meeting_id); return 1
if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("uso: python -m app.worker <meeting_id> <url>", file=sys.stderr); sys.exit(2)
    sys.exit(asyncio.run(_run(int(sys.argv[1]), sys.argv[2])))
