"""Worker: entra a la reunión, graba solo audio y cierra el registro."""
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

from . import db
from .audio import ChunkRecorder
from .config import get_settings
from .providers import detect_provider, is_valid_meeting_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bender.worker")

def _log(event: str, **fields) -> None:
    log.info(json.dumps({"event": event, **fields}))

_END_MARKERS = ("call ended", "you have left", "call has ended", "llamada finalizada", "has ended")
_JOINED_MARKERS = ("leave call", "abandonar la llamada", "microphone", "micrófono", "camera", "cámara")
# Estados PRE-join que contaminan los marcadores positivos (la barra de
# controles del preview de Meet dice "Turn off microphone/camera" y el prompt
# de medios dice "Permission needed" ANTES de entrar): si aparecen, aún no
# se ha entrado aunque "microphone"/"camera" estén presentes.
_NOT_JOINED_MARKERS = (
    "permission needed",
    "do you want people to see and hear you",
    "allow microphone and camera",
    "continue as guest",
    "sign in with google",
    # Español (Meet ES, reunión 28 — CDP en vivo): el prompt de medios
    # "¿Quieres que otras personas te vean y oigan?" + "Permitir micrófono y
    # cámara" + "Se necesita permiso" también contiene "micrófono"/"cámara".
    "se necesita permiso",
    "quieres que otras personas te vean",
    "permitir micrófono y cámara",
    # Teams ES pre-join (reuniones 31/32): "Escriba su nombre" / "Escriba un
    # nombre para unirse a la reunión" — el state JSON del HTML también
    # contenido marcadores de joined → falso positivo antes de entrar.
    "escriba su nombre",
    "escriba un nombre",
    "escriba tu nombre",
    # Meet ES green room (reunión 37 — CDP en vivo): "Escribe TU nombre"
    # (tuteo, no el "escriba" de Teams) + "Micrófono/Cámara no encontrado"
    # (sin fake device) + "Te unirás sin micrófono ni cámara" + el CTA
    # "Solicitar unirse" — todo contiene "micrófono"/"cámara" y cuela como
    # joined → el worker daba joined con el dialog de nombre delante.
    "escribe tu nombre",
    "micrófono no encontrado",
    "cámara no encontrada",
    "te unirás sin",
    "solicitar unirse",
    "en preparación",
    "podrás unirte",
)
# Salas de espera (bot esperando admisión): durante la espera el contador de
# participantes es 1 (solo el bot) pero NO debe disparar la salida automática.
_SOLO_WAITING_MARKERS = (
    "let you in shortly",            # Teams waiting room
    "be able to join in just a moment",  # Meet pre-admission
    "someone will let you in",
    "sala de espera",
    "te admitan",
    "waiting for the organizer",
    "esperando a que",
    # IN-CALL con la sala vacía (reunión 48): Teams muestra "Esperando a que
    # se unan otros usuarios" — NO es una sala de espera, es el estado del
    # call con 1 participante (el bot). El contador de participantes solo
    # aparece con el panel "Gente" abierto → count=None → el worker se
    # quedaba colgado para siempre. Este marcador in-call NO debe bloquear
    # el chequeo de salida sola: se trata como "sin contador" (out_strikes).
)
# Marcadores de "sala de espera REAL" (pre-admisión): sí bloquean la salida.
_SOLO_BLOCKING_MARKERS = (
    "let you in shortly",
    "be able to join in just a moment",
    "someone will let you in",
    "sala de espera",
    "te admitan",
    "alguien le permitirá entrar",
    "waiting for the organizer",
)


async def _wait_for_end(page, timeout_seconds: int, poll_seconds: float = 5.0, grace_seconds: int = 0, polish_seconds: int = 120, name: str = "", meeting_id: int | None = None) -> bool:
    """Espera el fin de la llamada.

    ``timeout_seconds`` es la espera máxima total (la limita el tope de
    duración de reunión, no un timeout de comprobación); ``grace_seconds``
    tolera fallos transitorios de ``page.content()`` (Meet re-renderizando,
    errores de red) antes de dar la llamada por terminada.

    Además vigila si el bot se queda SOLO (el anfitrión se va): cada
    ``_SOLO_CHECK_SECONDS`` mira el contador de participantes y, tras
    ``_SOLO_STRIKES`` comprobaciones seguidas en ≤1, pulsa "Salir de la
    llamada" (la plataforma mantiene la llamada viva con el bot dentro).

    ``polish_seconds``: durante los primeros segundos (los controles de la
    llamada aparecen con retardo: sala de espera → admisión) intenta cada
    5 s apagar cámara + micro hasta ver el estado "Turn on …".
    """
    elapsed = 0.0
    grace = 0.0
    solo_strikes = 0
    out_strikes = 0
    last_solo_check = 0.0
    last_polish = 0.0
    last_name_fill = 0.0
    participants_captured = False
    last_participant_try = 0.0
    loop = asyncio.get_event_loop()
    while elapsed < timeout_seconds:
        if page.is_closed():
            return True
        try:
            text = (await page.content()).lower()
            grace = 0.0
        except Exception:
            grace += poll_seconds
            if grace >= grace_seconds:
                return True
            await asyncio.sleep(poll_seconds)
            elapsed += poll_seconds
            continue
        if any(m in text for m in _END_MARKERS):
            return True
        now = loop.time()
        # Red de seguridad (reunión 37): el worker llegó aquí con el green
        # room de Meet delante (falso positivo de _is_joined por
        # "micrófono"/"cámara" del device bar). Si el dialog de nombre está
        # abierto: rellenarlo y re-cliquear el CTA cada 15 s.
        if name and ("escribe tu nombre" in text or "caracteres introducidos" in text):
            if now - last_name_fill >= 15:
                last_name_fill = now
                try:
                    _inp = page.locator('input[type="text"]:visible, input:not([type]):visible').first
                    if await _inp.count() > 0:
                        await _inp.fill(name, timeout=2000)
                        _log("name_dialog_refill", meeting_hint=name)
                except Exception:
                    pass
                for cta in ("Solicitar unirse", "Ask to join", "Continuar como invitado"):
                    try:
                        await page.get_by_role("button", name=cta).first.click(timeout=1500)
                        _log("name_dialog_recick", cta=cta)
                        break
                    except Exception:
                        continue
        # Captura de participantes periódica (reunión 49): el capture inicial
        # corre en el "joined" (sala de espera, sin panel "Gente") → []. Se
        # reintenta cada 20 s hasta estar in-call (fuera de sala de espera) y
        # obtener nombres reales → alimenta el prompt del LLM ("quién estaba").
        if meeting_id is not None and not participants_captured and now - last_participant_try >= 20:
            last_participant_try = now
            if not any(m in text for m in _SOLO_BLOCKING_MARKERS):
                try:
                    _parts = await _capture_participants(page)
                    if _parts:
                        _settings = get_settings()
                        db.update_meeting(_settings.data_dir, meeting_id,
                                          participants=json.dumps(_parts, ensure_ascii=False))
                        _log("participants_captured", meeting_id=meeting_id,
                             n=len(_parts), names=_parts[:10])
                        participants_captured = True
                except Exception:
                    pass
        # Polish mic/cámara (cada 5 s durante los primeros polish_seconds).
        if polish_seconds > 0 and elapsed < polish_seconds and now - last_polish >= 5:
            last_polish = now
            if await _media_polish_done(page):
                polish_seconds = 0
                _log("media_polish_done")
            else:
                await _polish_media_once(page)
        if now - last_solo_check >= _SOLO_CHECK_SECONDS:
            last_solo_check = now
            # Sala de espera REAL (pre-admisión) → no chequear. "Esperando a
            # que se unan otros usuarios" (in-call, sala vacía) NO bloquea:
            # sin contador → out_strikes → salida sola (reunión 48).
            if not any(m in text for m in _SOLO_BLOCKING_MARKERS):
                count = await _participant_count(page)
                if count is not None and count <= 1:
                    # Solo el bot en la llamada → irse.
                    solo_strikes += 1
                    out_strikes = 0
                    if solo_strikes >= _SOLO_STRIKES:
                        _log("solo_leave", strikes=solo_strikes, count=count)
                        await _click_leave(page)
                        return True
                elif count is None and not any(m in text for m in _JOINED_MARKERS):
                    # Sin contador Y sin controles de llamada: el anfitrión
                    # echó al bot (o cayó fuera de la llamada) → finalize.
                    out_strikes += 1
                    solo_strikes = 0
                    if out_strikes >= _SOLO_STRIKES:
                        _log("out_of_call", strikes=out_strikes)
                        await _click_leave(page)
                        return True
                elif count is None:
                    # Sin contador PERO con controles de llamada (barra in-call
                    # de Teams: "Salir" visible): el panel "Gente" está cerrado
                    # y no hay forma de leer el contador. "Esperando a que se
                    # unan otros usuarios" (sala vacía, reunión 48) → contar
                    # strikes igual: si lleva 3 chequeos sin contador y sin
                    # nadie más → irse.
                    out_strikes += 1
                    solo_strikes = 0
                    if out_strikes >= _SOLO_STRIKES:
                        _log("out_of_call", strikes=out_strikes,
                             reason="no_counter_in_call")
                        await _click_leave(page)
                        return True
                else:
                    solo_strikes = 0
                    out_strikes = 0
        await asyncio.sleep(poll_seconds)
        elapsed += poll_seconds
    return False


async def _is_joined(page) -> bool:
    try:
        text = (await page.content()).lower()
    except Exception:
        return False
    # Falsos positivos de la reunion 18: la barra de controles del preview de
    # Meet ("Turn off microphone (ctrl + d)", "Turn off camera") contiene
    # "microphone"/"camera" ANTES de unirse, y el prompt de medios
    # ("Permission needed", "Do you want people to see and hear you?")
    # también. Si alguno de esos estados está presente, aún no se ha entrado.
    if any(m in text for m in _NOT_JOINED_MARKERS):
        return False
    return any(m in text for m in _JOINED_MARKERS)


async def _click_join(page, labels) -> bool:
    for label in labels:
        # .first:Meet/Teams pueden renderar varios nodos con el mismo nombre
        # (diálogos ocultos) y el strict mode de Playwright rompería el click.
        # Fallback por texto: el botón de Teams a veces no expone role=button
        # (y algún CTA puede ser un <a>). force=True salta overlays/animaciones.
        for build in (
            lambda: page.get_by_role("button", name=label),
            lambda: page.locator(f'button:has-text("{label}"), [role="button"]:has-text("{label}"), a:has-text("{label}")'),
        ):
            try:
                locator = build()
            except Exception:
                continue
            for click_kw in ({"timeout": 2000}, {"timeout": 2000, "force": True}):
                try:
                    await locator.first.click(**click_kw)
                    return True
                except Exception:
                    continue
    return False


# Pantallas de Meet que NO son el lobby ni la llamada: si aparecen, no hay
# botón que pulsar y reintentar no sirve (el worker debe fallar con motivo).
_DEAD_END_MARKERS = (
    "you can't join this video call",   # sala sin anfitrión / código inválido
    "doesn't work on your browser",     # UA bloqueada (página de descarga)
    "returning to home screen",         # countdown de vuelta al home
)


async def _dead_end_reason(page) -> str | None:
    """Devuelve el motivo si la página es un callejón sin salida (no lobby)."""
    try:
        text = (await page.content()).lower()
    except Exception:
        return None
    for marker in _DEAD_END_MARKERS:
        if marker in text:
            return marker
    return None


async def _fill_name(page, name: str) -> None:
    # Teams light-meetings es React controlado: el .fill() de Playwright no
    # siempre actualiza su estado (reuniones 39/40: 'Unirse ahora' quedó
    # disabled con el valor vacío pese al fill). El setter nativo vía JS +
    # eventos input/change/keyup es lo verificado por CDP en la 40 (el botón
    # se habilita al instante). Fallback: selectores Playwright clásicos.
    # ES (Teams "Escriba su nombre" / Meet "Escribe tu nombre"): "nombre" NO
    # contiene "name" como substring → el selector EN nunca casaba (reuniones
    # 31/32: campo vacío → "Unirse ahora" deshabilitado → click no-op →
    # falso positive de _is_joined desde el state JSON del HTML).
    try:
        filled = await page.evaluate(
            """(name) => {
                const inp = [...document.querySelectorAll('input')].find(
                    x => x.offsetParent !== null && x.type === 'text');
                if (!inp) return null;
                const setter = Object.getOwnPropertyDescriptor(
                    window.HTMLInputElement.prototype, 'value').set;
                setter.call(inp, name);
                inp.dispatchEvent(new Event('input', {bubbles: true}));
                inp.dispatchEvent(new Event('change', {bubbles: true}));
                inp.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true}));
                return inp.value;
            }""",
            name,
        )
    except Exception:
        filled = None
    if filled == name:
        return
    for selector in (
        'input[aria-label*="nombre" i]', 'input[placeholder*="nombre" i]',
        'input[aria-label*="name" i]', 'input[placeholder*="name" i]',
    ):
        try:
            field = page.locator(selector).first
            if await field.count() > 0:
                await field.fill(name, timeout=3000)
                return
        except Exception:
            continue
    # Último recurso: el primer input de texto visible de la página.
    try:
        field = page.locator('input[type="text"]:visible, input:not([type]):visible').first
        if await field.count() > 0:
            await field.fill(name, timeout=3000)
    except Exception:
        pass


# --- Cámara off al entrar -------------------------------------------------
# El fake device de Chromium emite un video de test (radar verde) que las
# plataformas ponen en primer plano. El worker entra con cámara ON (fake) y
# la apaga en cuanto detecta la llamada; con la cámara apagada Meet/Teams
# muestran el avatar por defecto del participante.
_CAMERA_OFF_LABELS = ("Turn off camera", "Turn off video", "Stop video", "Stop camera", "Desactivar cámara", "Apagar cámara",
                      # Teams ES in-call (CDP crudo reunión 35): aria-label real
                      "Apagar la cámara")


async def _turn_off_camera(page) -> bool:
    for label in _CAMERA_OFF_LABELS:
        try:
            await page.get_by_role("button", name=label).first.click(timeout=1500)
            return True
        except Exception:
            continue
    return False


# --- Mic + cámara off (polish post-join) -----------------------------------
# La reunión 21 (Teams): el bot entró con micro y cámara del fake device
# activos y la plataforma spotlightó el video de test. Los controles de la
# llamada aparecen con retardo (sala de espera → admisión), así que el
# polish se ejecuta DENTRO de _wait_for_end (los primeros 120 s, cada 5 s)
# y se da por hecho cuando la página muestra el estado opuesto
# ("Turn on …" / "Activar …") = ya apagados.
_MIC_OFF_LABELS = ("Turn off microphone", "Desactivar micrófono", "Apagar micrófono", "Silenciar micrófono", "Mute",
                   # Teams ES in-call (CDP crudo reunión 35): aria-labels reales
                   "Desactivar audio del micrófono")
# "Activar cámara" es substring de "DESACTIVAR cámara" (y lo mismo con
# micrófono): el check naive daba polish_done=true con la cámara ENCENDIDA
# (Álvaro: "se sigue viendo un video") → lookbehind para excluir
# desactivar/reactivar. EN: "Turn off camera" no contiene "turn on camera"
# (ok), pero por simetría todo va por regex.
_TURNED_ON_RE = __import__("re").compile(
    r"(?<!des)(?<!re)activar (cámara|camara|micrófono|microfono|video)|encender la (cámara|videocámara|video)|reactivar audio del micrófono", __import__("re").I)
_TURNED_ON_MARKERS = ("turn on camera", "turn on video", "turn on microphone", "start video", "unmute", "dessilenciar", "iniciar video")


async def _media_polish_done(page) -> bool:
    try:
        text = (await page.content()).lower()
    except Exception:
        return False
    return bool(_TURNED_ON_RE.search(text)) or any(m in text for m in _TURNED_ON_MARKERS)


async def _polish_media_once(page) -> None:
    """Un intento de apagar cámara + micro (best-effort, sin excepciones)."""
    for labels in (_CAMERA_OFF_LABELS, _MIC_OFF_LABELS):
        for label in labels:
            try:
                await page.get_by_role("button", name=label).first.click(timeout=1200)
                _log("media_off_click", label=label)
                break
            except Exception:
                continue


# --- Captura de participantes (para el acta y el resumen) -------------------
_PEOPLE_LABELS = ("Gente", "People", "Participantes", "Participants", "Show participants", "Mostrar participantes", "View participants")


async def _capture_participants(page) -> list[str]:
    """Best-effort: abre el panel de participantes y devuelve los nombres
    visibles (Teams/Meet). 15 s de tope; [] si no se puede. Se guarda en
    meetings.participants y alimenta el prompt del resumen LLM."""
    loop = asyncio.get_event_loop()
    deadline = loop.time() + 15
    opened = False
    # Click SINTETICO via evaluate: Teams ignora los eventos de raton de CDP
    # (Input.dispatchMouseEvent, los que emite get_by_role().click()) — mismo
    # hallazgo que 'Unirse ahora' (reunion 44/50). El boton 'Gente' necesita
    # .click() del DOM o el panel nunca abre → names=[] → participants=None.
    for label in _PEOPLE_LABELS:
        try:
            clicked = await page.evaluate(
                """(label) => {
                    const lc = label.toLowerCase();
                    const btn = [...document.querySelectorAll('button')].find(b => {
                        const t = ((b.innerText || '') + ' ' + (b.getAttribute('aria-label') || '')).trim().toLowerCase();
                        return t && (t.includes(lc) || lc.includes(t));
                    });
                    if (btn) { btn.click(); return true; }
                    return false;
                }""",
                label,
            )
            if clicked:
                opened = True
                break
        except Exception:
            continue
    if not opened:
        return []
    await asyncio.sleep(3)
    names: list[str] = []
    try:
        names = await page.evaluate("""() => {
            const out = [];
            // 1) Selectores específicos de nombre (Teams/Meet)
            const sel = '[data-tid*="participant-name" i], [data-tid*="participantname" i], '
                + '[data-tid*="display-name" i], [data-tid*="persona-name" i], '
                + '[role="dialog"] li, [role="listitem"]';
            for (const el of document.querySelectorAll(sel)) {
                const t = (el.innerText || '').trim().split('\\n')[0].slice(0, 60);
                if (t && t.length > 1) out.push(t);
            }
            if (out.length) return [...new Set(out)].slice(0, 50);
            // 2) Fallback: texto del roster de Teams (calling-roster-attendees)
            //    quitando ruido (labels de UI, contadores, estados).
            const ros = document.querySelector('[data-tid="calling-roster-attendees"]')
                || document.querySelector('[data-tid*="roster" i]');
            if (ros) {
                const noise = /^(participantes|participants|compartir invitación|share invitation|en esta reunión.*|in this meeting.*|buscar.*|search.*|filtros.*|filters.*|ordenar.*|sort.*|más opciones.*|more options.*|silenciado.*|muted.*|presentando.*|presenting.*|compartiendo.*|sharing.*|\\d+.*)$/i;
                const lines = (ros.innerText || '').split('\\n').map(l => l.trim())
                    .filter(l => l.length > 1 && l.length < 50 && !noise.test(l));
                return [...new Set(lines)].slice(0, 50);
            }
            return [];
        }""")
    except Exception:
        pass
    try:
        await page.keyboard.press("Escape")
    except Exception:
        pass
    _log("capture_participants", opened=opened, n=len([n for n in names if n]))
    return [n for n in names if n]


# --- Tracker de hablante por DOM (Teams: resaltado del que habla) ----------
# Teams ilumina/resalta el nombre del participante activo en el tile y en el
# roster. El navegador del bot renderiza esa UI → leer el resaltado cada ~1.5 s
# da una línea de tiempo {t (epoch), name} SIN modelos de diarización. Los
# nombres son los display-names reales de Teams (misma fuente que el roster
# `calling-roster-attendees`), nunca inventados.
#
# SELECTOR: los candidatos de abajo se PRUEBAN en vivo y el que case se loguea
# (`speaker_detector` con strategy+selector). SPEAKER_SELECTOR (env/override de
# config, CSV) permite fijar el selector exacto verificado sin tocar código.
# Si ningún candidato case, `speaker_probe` vuelca (throttled 60 s) las
# clases/attrs de los elementos que parecen resaltado (speak/active/highlight/
# selected) para cazar el selector real en la reunión en vivo (PASO 0).
_SPEAKER_POLL_SECONDS = 1.5
_SPEAKER_PROBE_SECONDS = 60.0
_SPEAKER_SELECTORS_DEFAULT = (
    '[data-tid*="speaking" i]',
    '[class*="speaking" i]',
    '[aria-label*="hablando" i]',
    '[aria-label*="is speaking" i]',
    '[data-tid="active-speaker"]',
    '[data-tid*="active-speaker" i]',
)

# JS de detección: para cada selector candidato (en orden), busca el primero
# visible y extrae el nombre subiendo por ancestros hasta un tile con nombre
# (aria-label del tile o [data-tid*=name]). Devuelve {name, strategy, selector}
# o null. `window.__spk` inyecta la lista de selectores desde Python.
_SPEAKER_DETECT_JS = """() => {
    const sels = (window.__spk && window.__spk.length) ? window.__spk : [];
    const cleanName = (s) => (s || '')
        .replace(/[,\\u2013\\-—]\\s*(is speaking|speaking|está hablando|hablando|hablano).*$/i, '')
        .replace(/\\s+/g, ' ').trim();
    const nameFrom = (el) => {
        let node = el;
        for (let i = 0; i < 6 && node; i++) {
            const lbl = cleanName(node.getAttribute ? node.getAttribute('aria-label') : '');
            if (lbl && lbl.length > 1 && lbl.length < 60) return lbl;
            if (node.querySelector) {
                const nm = node.querySelector('[data-tid*="participant-name" i], [data-tid*="display-name" i], [data-tid*="persona-name" i]');
                if (nm) {
                    const t = cleanName((nm.innerText || '').split('\\n')[0]);
                    if (t && t.length > 1 && t.length < 60) return t;
                }
            }
            node = node.parentElement;
        }
        const t = cleanName((el.innerText || '').split('\\n')[0]);
        return (t && t.length > 1 && t.length < 60) ? t : null;
    };
    for (let i = 0; i < sels.length; i++) {
        let els;
        try { els = [...document.querySelectorAll(sels[i])]; } catch (e) { continue; }
        for (const e of els) {
            if (e.offsetParent === null) continue;
            const n = nameFrom(e);
            if (n) return {name: n, strategy: 'selector', selector: sels[i]};
        }
    }
    return null;
}"""

# JS de sondeo (PASO 0): vuelca fingerprint de elementos que parecen indicador
# de hablante activo (class/data-tid/aria-label con speak|active|highlight|
# selected|current) para identificar el selector real en una reunión en vivo.
_SPEAKER_PROBE_JS = """() => {
    const out = [];
    const all = document.querySelectorAll('[class], [data-tid], [aria-label]');
    for (const el of all) {
        if (out.length >= 25) break;
        const cls = (typeof el.className === 'string') ? el.className : '';
        const tid = el.getAttribute('data-tid') || '';
        const aria = el.getAttribute('aria-label') || '';
        const hay = (cls + ' ' + tid + ' ' + aria).toLowerCase();
        if (!/speak|active|highlight|selected|current|talking/.test(hay)) continue;
        if (el.offsetParent === null) continue;
        out.push({
            tag: el.tagName,
            cls: cls.slice(0, 120),
            tid: tid.slice(0, 60),
            aria: aria.slice(0, 80),
            txt: (el.innerText || '').trim().split('\\n')[0].slice(0, 40),
        });
    }
    return out;
}"""


def _speaker_selectors() -> list[str]:
    """Selectores candidatos: override (SPEAKER_SELECTOR, CSV) primero, luego
    los defaults. El override permite fijar el selector verificado en vivo."""
    override = (os.getenv("SPEAKER_SELECTOR") or "").strip()
    sels = [s.strip() for s in override.split(",") if s.strip()] if override else []
    return sels + list(_SPEAKER_SELECTORS_DEFAULT)


async def _detect_active_speaker(page) -> dict | None:
    """{'name', 'strategy', 'selector'} del hablante activo según el DOM, o None."""
    sels = _speaker_selectors()
    await page.evaluate("s => { window.__spk = s; }", sels)
    try:
        res = await page.evaluate(_SPEAKER_DETECT_JS)
    except Exception:
        return None
    if isinstance(res, dict) and res.get("name"):
        return res
    return None


async def _track_speakers(page, data_dir, meeting_id: int) -> None:
    """Loop de tracking (tarea de fondo): detecta el hablante activo cada
    ~1.5 s y persiste la línea de tiempo [{t, name}] en meetings.speaker_timeline.
    Solo lectura de DOM + escrituras SQLite; nunca interfiere con join/salida.
    Anyade entradas solo en CAMBIO de hablante (turnos), con t=epoch absoluto
    (alinear con started_at de la reunión + timestamps de Whisper)."""
    timeline: list[dict] = []
    last_name = None
    last_probe = 0.0
    probed_strategy = None
    while True:
        hit = None
        try:
            hit = await _detect_active_speaker(page)
        except Exception:
            hit = None
        if hit:
            if hit.get("strategy") != probed_strategy:
                probed_strategy = hit.get("strategy")
                _log("speaker_detector", meeting_id=meeting_id,
                     strategy=hit.get("strategy"), selector=hit.get("selector"))
            name = hit["name"]
            if name != last_name:
                last_name = name
                timeline.append({"t": round(time.time(), 1), "name": name})
                try:
                    db.update_meeting(data_dir, meeting_id,
                                      speaker_timeline=json.dumps(timeline, ensure_ascii=False))
                except Exception:
                    pass
                _log("speaker_change", meeting_id=meeting_id, name=name, n=len(timeline))
        else:
            last_name = None  # nadie detectado → el próximo turno vuelve a contar
            # Sondeo PASO 0 (throttled): volcar candidatos de resaltado para
            # cazar el selector real si los defaults no casan.
            now = time.time()
            if now - last_probe >= _SPEAKER_PROBE_SECONDS:
                last_probe = now
                try:
                    probe = await page.evaluate(_SPEAKER_PROBE_JS)
                except Exception:
                    probe = None
                if probe:
                    _log("speaker_probe", meeting_id=meeting_id, candidates=probe[:15])
        await asyncio.sleep(_SPEAKER_POLL_SECONDS)


# --- Salida cuando el bot se queda solo ------------------------------------
# _wait_for_end solo termina con marcadores de "llamada finalizada"; si el
# anfitrión se va y el bot sigue, la llamada no termina sola. Cada
# _SOLO_CHECK_SECONDS se mira el contador de participantes; si lleva
# _SOLO_STRIKES comprobaciones seguidas (3 × 10 s = 30 s) en ≤1 (solo el
# bot), se pulsa "Salir de la llamada".
_SOLO_CHECK_SECONDS = 10
_SOLO_STRIKES = 3
_LEAVE_LABELS = ("Leave call", "Salir de la llamada", "Salir", "Leave", "Hang up", "Colgar", "Terminate & leave", "Finalizar y salir")


async def _participant_count(page) -> int | None:
    """Contador de participantes de la página (None si no se encuentra)."""
    import re
    try:
        # innerText (texto visible) en vez de page.content() (HTML): el HTML
        # mete artefactos — 'Participantes</h3>...<span>3' casaba el regex
        # genérico y devolvía 3 (un dígito del markup) en vez de 'En esta
        # reunión (1)' → count=3 > 1 → el bot nunca se veía solo → no salía
        # (reunión 53, solo en la llamada con 1 participante).
        text = (await page.evaluate("document.body.innerText")).lower()
    except Exception:
        return None
    # Patrones ESPECÍFICOS primero (contador explícito de la reunión de Teams).
    for pattern in (
        r"en esta reunión\s*\(?\s*(\d{1,3})",
        r"in this meeting\s*\(?\s*(\d{1,3})",
        r"(\d{1,3})\s*(?:participantes|participants|personas|people|gente)",
        r"(?:participantes|participants|personas|people|gente)\D{0,6}?(\d{1,3})",
    ):
        m = re.search(pattern, text)
        if m:
            return int(m.group(1))
    return None


async def _click_leave(page) -> bool:
    for label in _LEAVE_LABELS:
        try:
            await page.get_by_role("button", name=label).first.click(timeout=2000)
            return True
        except Exception:
            continue
    return False


async def _wipe_guest_state(context) -> None:
    """Borra cookies/permisos del invitado anónimo antes de un re-knock.

    Meet ejecuta un bot-check sobre el knock del invitado anónimo y puede
    rechazarlo ("You can't join this video call" en ~1.5 s). El patrón que
    usa Vexa en producción: re-knockear con la identidad Google limpia
    (cookies + storage de meet/accounts/google) y backoff entre intentos.
    """
    for meth in ("clear_cookies", "clear_permissions"):
        try:
            await getattr(context, meth)()
        except Exception:
            pass


async def _teams_atomic_join(page, name: str) -> bool:
    """Teams: rellenar nombre + click en UNA sola llamada JS atómica.

    El pre-join de Teams light-meetings es React controlado y limpia el
    input en re-renders; el .fill() de Playwright no cuajaba (reuniones
    39/40/42: 'Unirse ahora' disabled con valor vacío pese al fill → 5
    knocks 'no appeared'). Fill + click sin hueco entre medias (verificado
    por CDP: el botón se habilita al instante).

    OJO al leer .disabled (reunión 43): el pre-join de Teams renderiza el
    botón con disabled=True y lo habilita en un re-render posterior; si se
    evalúa disabled en el mismo tick que el fill, sale True y el click se
    saltaba → 'no appeared'. Se hace click incondicional (el DOM descarta
    los clicks de botones disabled) y el éxito se confirma por cambio de
    página (sala de espera / in-call), no por el return del JS.

    OJO AL CLICK (reunión 44): el listener de 'Unirse ahora' de Teams solo
    responde a CLICKS SINTETICOS (.click() del DOM). Los eventos de ratón
    de CDP (Input.dispatchMouseEvent, los que emite locator.click() de
    Playwright) los descarta → el botón no hace nada. Por eso el click va
    DENTRO del propio evaluate (btn.click()), verificado por CDP: js-click
    → 'Hola, Bender. Alguien le permitirá entrar en breve.' al instante.

    OJO AL TIMING (reunión 49, revisión completa): Teams HABILITA el botón
    un re-render DESPUÉS de que el input reciba el valor (React controlado).
    Fill + click en el mismo tick → botón aún disabled → el DOM descarta el
    click → 'no appeared' ×5 (el worker nunca veía el botón habilitado).
    Solución: bucle dentro del evaluate que reintenta el click cada 250 ms
    hasta 12 s — en cuanto React habilita el botón, el click engancha.

    OJO A LA CONFIRMACIÓN (reunión 50): el click puede llevar a la sala de
    espera CON RETARSO (más de 2.5 s). Un check único a los 2.5 s se perdía
    la transición → devolvía False → en la siguiente iteración el bucle de
    retry se gastaba 12 s buscando un botón que ya no existe (la página ya
    era el lobby) sin comprobar nunca '¿ya estoy en el lobby?' → nunca
    confirmaba → 'no appeared' ×5. Solución: (1) el JS comprueba al inicio y
    en cada iteración si YA estamos en sala de espera / in-call ('already');
    (2) la confirmación es un polling de hasta 8 s (16 × 500 ms), no un
    check único.
    """
    try:
        # ESTABILIZAR la página antes del evaluate (reunión 52): Teams sigue
        # redirigiendo (/meet → v2 → light-meetings → postbacks) DESPUÉS de
        # que page.goto(domcontentloaded) retorna. Si el evaluate corre durante
        # una navegación → "Execution context was destroyed" → el atomic join
        # moría siempre (atomic_join_exception). Esperamos a que el pre-join
        # esté renderizado (botón 'Unirse ahora' presente) y la red en reposo.
        try:
            await page.wait_for_selector(
                "button:has-text('Unirse ahora'), button:has-text('Join now'), "
                "button:has-text('Continuar sin audio')",
                timeout=20000,
            )
        except Exception:
            pass
        try:
            await page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        await asyncio.sleep(1)
        result = await page.evaluate(
            """async (name) => {
                const sleep = (ms) => new Promise(r => setTimeout(r, ms));
                const already = () => {
                    const t = document.body.innerText.toLowerCase();
                    return t.includes('alguien le permitirá entrar')
                        || t.includes('sala de espera')
                        || t.includes('will let you in')
                        || t.includes('leave call')
                        || t.includes('esperando a que se unan')
                        || t.includes('abandonar la llamada');
                };
                if (already()) return 'already';
                const inp = [...document.querySelectorAll('input')].find(
                    x => x.offsetParent !== null && x.type === 'text');
                if (inp) {
                    const setter = Object.getOwnPropertyDescriptor(
                        window.HTMLInputElement.prototype, 'value').set;
                    setter.call(inp, name);
                    inp.dispatchEvent(new Event('input', {bubbles: true}));
                    inp.dispatchEvent(new Event('change', {bubbles: true}));
                    inp.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true}));
                }
                // Reintentar el click hasta 12 s: el botón se habilita con
                // retardo (re-render React posterior al fill). El DOM descarta
                // los clicks de botones disabled, así que reintentamos hasta
                // que 'Unirse ahora' (o el fallback) esté habilitado.
                for (let i = 0; i < 48; i++) {
                    if (already()) return 'already';
                    const btn = [...document.querySelectorAll('button')].find(
                        b => (b.innerText || '').trim() === 'Unirse ahora');
                    if (btn && !btn.disabled) { btn.click(); return 'join'; }
                    const alt = [...document.querySelectorAll('button')].find(
                        b => /Continuar sin audio|Continue without/i.test(b.innerText || ''));
                    if (alt && !alt.disabled) { alt.click(); return 'alt'; }
                    await sleep(250);
                }
                return null;
            }""",
            name,
        )
        _log("atomic_join_js", result=result)
        if result is None:
            # El botón nunca apareció/habilitó y no estamos en el lobby.
            return False
        # Confirmación por polling (hasta 8 s): el click (este o un intento
        # anterior) puede tardar en llevar a sala de espera / in-call.
        last_txt = ""
        for _ in range(16):
            await asyncio.sleep(0.5)
            try:
                txt = (await page.evaluate("document.body.innerText"))[:600].lower()
                last_txt = txt
            except Exception:
                txt = ""
            if ("alguien le permitirá entrar" in txt
                    or "will let" in txt
                    or "unirse a la reunión" in txt
                    or "ha entrado" in txt
                    or "sala de espera" in txt
                    or "leave call" in txt
                    or "abandonar la llamada" in txt
                    or "esperando a que se unan" in txt):
                _log("atomic_join_confirmed", result=result)
                return True
        _log("atomic_join_unconfirmed", result=result, txt=last_txt[:140])
        return False
    except Exception as e:
        _log("atomic_join_exception", err=str(e)[:200])
        return False


async def _join(page, context, url: str, name: str, labels, *, max_knocks: int = 5) -> None:
    """Knock loop: hasta ``max_knocks`` intentos de unirse.

    Cada knock: navigate → espera activa del botón → click → espera de
    admisión (60 s, descartando el prompt de permisos). Si Meet rechaza el
    knock (dead-end) o no aparece botón, se limpia la identidad del invitado
    y se reintenta con backoff (2/4/8/16 s) — el rechazo de Meet sobre el
    knock anónimo suele ser transitorio (bot-check), no definitivo.
    """
    loop = asyncio.get_event_loop()
    last_reason = "no appeared"
    for knock in range(1, max_knocks + 1):
        _log("knock", knock=knock, max=max_knocks)
        if knock > 1:
            await _wipe_guest_state(context)
            await asyncio.sleep(min(2 ** (knock - 1), 16))
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        # Meet renderiza el lobby ("Ask to join") ~2 s después del DOM; Teams
        # redirige (/meet → v2 → light-meetings) y pinta el pre-join a los ~9-16 s.
        # Meet ES (reunión 26): el green room se queda en "En preparación… Podrás
        # unirte en un momento" y el CTA tarda >30 s en aparecer — con la ventana
        # de 30 s el worker recargaba antes y el prepare nunca completaba.
        deadline = loop.time() + 60
        joined = False
        while loop.time() < deadline:
            # Fast path Teams (reuniones 39/40/42/43): fill + click atómico
            # en una llamada JS — el pre-join React limpia el input entre el
            # fill de Playwright y el click → 'Unirse ahora' disabled →
            # 'no appeared' ×5. Si la página aún no tiene el botón (o el
            # click no llevó a sala de espera/call), cae al flujo clásico.
            if name and "teams" in url:
                if await _teams_atomic_join(page, name):
                    _log("atomic_join_clicked", meeting_hint=name)
                    joined_deadline = loop.time() + 60
                    cam_deadline = None
                    while loop.time() < joined_deadline:
                        if await _is_joined(page):
                            if cam_deadline is None:
                                cam_deadline = loop.time() + 12
                            if await _turn_off_camera(page) or loop.time() >= cam_deadline:
                                joined = True
                                break
                            await asyncio.sleep(1)
                            continue
                        await asyncio.sleep(1)
                    break
            # El campo de nombre de Teams hidrata tarde (no existe en el DOM
            # inicial): rellenarlo en cada iteración (idempotente: count() primero).
            if name:
                await _fill_name(page, name)
            # Dialog de permisos de medios (Meet ES: "¿Quieres que otras
            # personas te vean y oigan en la reunión?"): se superpone al CTA
            # y el click queda interceptado por el overlay (reunión 30:
            # "no appeared" con "Solicitar unirse" delante). Despejarlo
            # ANTES de buscar el botón de entrada.
            for dismiss in ("Permitir micrófono y cámara", "Allow microphone and camera"):
                try:
                    await page.get_by_role("button", name=dismiss).first.click(timeout=800)
                    break
                except Exception:
                    continue
            if await _click_join(page, labels):
                # Tras el click: prompt de permisos de medios o lobby de
                # admisión. Esperar hasta 60 s a que _is_joined confirme.
                joined_deadline = loop.time() + 60
                cam_deadline = None
                while loop.time() < joined_deadline:
                    # 1) ¿Join confirmado? _is_joined ya excluye el preview y
                    #    el prompt de medios con _NOT_JOINED_MARKERS (bug de la
                    #    reunión 18: "microphone" de la barra de controles del
                    #    preview daba falso positivo antes de entrar).
                    if await _is_joined(page):
                        if cam_deadline is None:
                            cam_deadline = loop.time() + 12
                        # Apagar la cámara fake (el fake device de Chromium
                        # emite un video de test que la plataforma pone en
                        # primer plano). Los controles aparecen con retardo:
                        # intentar hasta 12 s; si no hay botón, entrar igual.
                        if await _turn_off_camera(page) or loop.time() >= cam_deadline:
                            joined = True
                            break
                        await asyncio.sleep(1)
                        continue
                    # 1b) Dialog de nombre de Meet ("Escribe tu nombre para
                    #     unirte", 0/60 — CDP reunión 34): el CTA abre un
                    #     dialog propio que el worker no rellenaba → el knock
                    #     moría sin nombre. Rellenarlo en cada iteración.
                    try:
                        _t = (await page.content()).lower()
                    except Exception:
                        _t = ""
                    if "escribe tu nombre" in _t or "caracteres introducidos" in _t:
                        try:
                            _inp = page.locator('input[type="text"]:visible, input:not([type]):visible').first
                            if await _inp.count() > 0:
                                await _inp.fill(name, timeout=2000)
                                _log("name_dialog_filled", meeting_id=meeting_id)
                        except Exception:
                            pass
                        await asyncio.sleep(1)
                    # 2) ¿Prompt de permisos de medios? Resuélvelo (EN y ES:
                    #    "Allow microphone and camera" / "Permitir micrófono y cámara").
                    for allow_label in ("Allow microphone and camera", "Permitir micrófono y cámara"):
                        try:
                            await page.get_by_role("button", name=allow_label).click(timeout=1500)
                            break
                        except Exception:
                            continue
                    await asyncio.sleep(1)
                break
            reason = await _dead_end_reason(page)
            if reason:
                last_reason = reason
                break
            await asyncio.sleep(1)
        if joined:
            return
        _log("knock_failed", knock=knock, reason=last_reason)
    raise RuntimeError(
        f"No se encontró el botón de entrada a la reunión tras {max_knocks} intentos "
        f"(último estado de Meet: «{last_reason}»: la sala puede no tener anfitrión "
        "activo, el código es inválido, o Meet rechazó el knock del invitado anónimo "
        "en todos los intentos)"
    )


async def _join_meet(page, context, url: str, name: str) -> None:
    # Meet tiene dos variantes de pre-join: la clásica (campo de nombre +
    # "Ask to join"/"Join now") y la nueva (preview + "Continue as guest").
    # Cubrir las tres; la del screenshot de join-fail/meeting-16 es "Continue
    # as guest" y el worker solo buscaba las otras dos → 5 knocks quemados.
    # Labels en ESPAÑOL también: con locale es-ES (reunión 26) Meet renderiza
    # "Continuar como invitado"/"Únete ahora" y el worker no los encontraba.
    await _join(page, context, url, name, ("Ask to join", "Join now", "Continue as guest",
                                           "Continuar como invitado", "Únete ahora", "Unirse ahora", "Pedir unirse",
                                           "Solicitar unirse"))


async def _join_teams(page, context, url: str, name: str) -> None:
    # Teams ES (reunión 27, CDP en vivo): el botón es "Unirse ahora" — con
    # locale es-ES el worker solo buscaba "Join now" y no lo veía.
    await _join(page, context, url, name, ("Join now", "Join meeting", "Unirse ahora", "Unirse a la reunión"))


async def join_and_record(meeting_id: int, url: str) -> Path:
    settings = get_settings()
    if not is_valid_meeting_url(url):
        raise ValueError(f"URL no reconocida: {url}")
    provider = detect_provider(url)
    _log("join_started", meeting_id=meeting_id, provider=provider)
    recorder = ChunkRecorder(meeting_id=meeting_id, data_dir=settings.data_dir, sink=settings.audio_sink, chunk_seconds=settings.record_chunk_seconds)
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        # --disable-blink-features=AutomationControlled: sin esto Meet ve
        # navigator.webdriver=true y rechaza el join ANTES del green room
        # ("You can't join this video call", sin botón ni campo de nombre).
        # channel="chromium": headless nuevo con el Chromium completo (mejor
        # fingerprint que chrome-headless-shell, el headless viejo de Playwright).
        # Perfil persistente (data/browser-profile): si existe (login Google de
        # Álvaro hecho con scripts/bender-google-login.sh), el bot entra como
        # participante firmado — Meet deja de servir el dead-end al invitado
        # anónimo (bot-check) y Teams no lo trata como guest.
        args = ["--use-fake-ui-for-media-stream", "--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled",
                # OJO: sin --use-fake-device-for-media-stream. El fake device
                # ("Fake Default Audio Input" + video radar) es la firma de
                # bot que ve el bot-check de Meet (CDP reunión 33: green room
                # → "En preparación…" → "No puedes unirte"). El bot solo
                # ESCUCHA (graba el audio del sistema), no emite nada.
                # CDP en puerto fijo por reunión (9300+id): inspección en vivo
                # del navegador del bot durante el join (chrome://inspect o
                # playwright connect_over_cdp).
                f"--remote-debugging-port={9300 + meeting_id}",
                # Locale es-ES: Meet/Teams renderizan en español igual que el
                # usuario real de Álvaro (menos huella de "gringo headless").
                "--lang=es-ES,es"]
        ua = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        # Chrome estable si existe (fingerprint real, no Chromium de Playwright)
        # — el bot-check de Meet es más laxo con Chrome. Fallback: chromium.
        import os.path as _p
        _channel = "chrome" if (_p.exists("/usr/bin/google-chrome") or _p.exists("/opt/google/chrome/chrome")) else "chromium"
        # Xvfb (DISPLAY presente) → browser HEADED en display virtual: el
        # bot-check de Meet rechazaba al invitado anónimo headless
        # ("En preparación…" → "No puedes unirte a esta videollamada", CDP en
        # vivo reunión 33). Headed + display real = menos señal de bot.
        import os as _os
        _headed = bool(_os.environ.get("DISPLAY"))
        profile_dir = settings.data_dir / "browser-profile"
        browser = None

        async def _do_launch(ch: str):
            if profile_dir.is_dir() and any(profile_dir.iterdir()):
                ctx = await p.chromium.launch_persistent_context(str(profile_dir), channel=ch, headless=not _headed, args=args, user_agent=ua, locale="es-ES", timeout=45000)
                return None, ctx
            b = await p.chromium.launch(channel=ch, headless=not _headed, args=args, timeout=45000)
            return b, await b.new_context(permissions=[], user_agent=ua, locale="es-ES")

        try:
            browser, context = await _do_launch(_channel)
            _log("browser_launched", meeting_id=meeting_id, channel=_channel, headed=_headed)
        except Exception as e:
            # Chrome headed colgado en LXC (Meet 36: launch timeout 180 s sin
            # levantar el CDP ni con --disable-gpu; el chromium headed SÍ
            # levanta — reunión 35 dentro de la llamada) → fallback rápido.
            if _channel != "chromium":
                _log("channel_fallback", meeting_id=meeting_id, channel="chromium", err=str(e)[:150])
                browser, context = await _do_launch("chromium")
            else:
                raise
        # Stealth adicional: webdriver undefined + window.chrome presente.
        await context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            window.chrome = window.chrome || {runtime: {}};
        """)
        page = await context.new_page()
        speaker_task = None
        try:
            _log("permissions", meeting_id=meeting_id, granted=[])
            recorder.start()
            db.update_meeting(settings.data_dir, meeting_id, status="processing", started_at=db.now_iso(settings.tz))
            try:
                if provider == "meet":
                    await _join_meet(page, context, url, settings.bot_display_name)
                else:
                    await _join_teams(page, context, url, settings.bot_display_name)
            except RuntimeError:
                # Diagnóstico: captura de la pantalla en la que falló el join
                # (dead-end de Meet, pre-join de Teams…) en <data>/join-fail/.
                try:
                    fail_dir = settings.data_dir / "join-fail"
                    fail_dir.mkdir(parents=True, exist_ok=True)
                    shot = fail_dir / f"meeting-{meeting_id}.png"
                    await page.screenshot(path=str(shot))
                    _log("join_screenshot", meeting_id=meeting_id, path=str(shot), url=page.url[:200])
                except Exception:
                    pass
                raise
            _log("joined", meeting_id=meeting_id, provider=provider)
            # Captura de participantes (best-effort, 15 s): alimenta el acta
            # y el prompt del resumen LLM ("los asistentes que han estado").
            try:
                participants = await _capture_participants(page)
                if participants:
                    db.update_meeting(settings.data_dir, meeting_id, participants=json.dumps(participants, ensure_ascii=False))
                    _log("participants_captured", meeting_id=meeting_id, n=len(participants), names=participants[:10])
            except Exception:
                pass
            # Tracker de hablante por DOM (tarea de fondo, solo lectura):
            # línea de tiempo {t, name} en meetings.speaker_timeline. Se
            # cancela al salir (finally) — no interfiere con _wait_for_end.
            speaker_task = asyncio.create_task(_track_speakers(page, settings.data_dir, meeting_id))
            ended = await _wait_for_end(
                page,
                timeout_seconds=settings.max_meeting_minutes * 60,
                poll_seconds=float(settings.end_poll_seconds),
                grace_seconds=settings.end_check_timeout_seconds,
                name=settings.bot_display_name,
                meeting_id=meeting_id,
            )
            _log("meeting_end_wait", meeting_id=meeting_id, ended=ended)
        finally:
            try:
                if speaker_task is not None:
                    speaker_task.cancel()
                    await speaker_task
            except Exception:
                pass
            try:
                await context.close()
            except Exception:
                pass
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass
            final = recorder.stop_and_finalize()
    return final


async def _run(meeting_id: int, url: str) -> int:
    settings = get_settings()
    try:
        final = await join_and_record(meeting_id, url)
        db.update_meeting(settings.data_dir, meeting_id, ended_at=db.now_iso(settings.tz), audio_path=str(final), status="processing")
        jobs_dir = settings.data_dir / "jobs"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        (jobs_dir / f"{meeting_id}.json").write_text(json.dumps({"meeting_id": meeting_id, "audio_path": str(final)}), encoding="utf-8")
        return 0
    except Exception as exc:
        _log("error", meeting_id=meeting_id, error=str(exc)[:500])
        try:
            db.update_meeting(settings.data_dir, meeting_id, status="error", ended_at=db.now_iso(settings.tz), error_message=str(exc)[:500])
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("uso: python -m app.worker <meeting_id> <url>", file=sys.stderr)
        sys.exit(2)
    sys.exit(asyncio.run(_run(int(sys.argv[1]), sys.argv[2])))
