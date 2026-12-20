"""Screenshot-Loop: Erfassung aller Monitore, Aenderungserkennung, Leerlauf-/Sperr-Erkennung, Deny-Listen.

Ein Frame wird nur gespeichert, wenn er sich gegenueber dem *zuletzt gespeicherten* Frame desselben
Monitors ausreichend unterscheidet, das Vordergrundfenster gewechselt hat oder der laufende Block
zu alt ist. Unveraenderte Frames verlaengern nur ts_end des offenen Eintrags (gepuffert).
Fenster auf der Ausschlussliste werden im Bild geschwaerzt, bevor es verglichen, gespeichert oder an die
Texterkennung gegeben wird; ihr Titel wird nicht gespeichert. Der Rest des Bildschirms wird weiter aufgenommen.
Alle Bildverarbeitung passiert im Speicher; es werden keine Bilddateien geschrieben.
"""
from __future__ import annotations

import enum
import io
import logging
import math
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from PIL import Image, ImageChops, ImageDraw

from . import timeutil, winutil
from .config import Config, data_dir
from .storage import Storage

log = logging.getLogger(__name__)

DIFF_WIDTH = 160
PIXEL_DELTA = 24
EXTEND_FLUSH_SECONDS = 30
EXTEND_FLUSH_MAX = 50
ERROR_LOG_INTERVAL = 60
WEBP_METHOD = 2              # Kodieraufwand; siehe encode_webp
EXCLUDED_TITLE = "Ausgeschlossenes Fenster"   # gespeicherter Titel statt des echten eines ausgeschlossenen Fensters
BLACKED_DETAIL = "ausgeschlossene Fenster geschwärzt"


class CaptureState(str, enum.Enum):
    STARTING = "starting"
    RECORDING = "recording"
    PAUSED = "paused"
    LOCKED = "locked"
    IDLE = "idle"
    EXCLUDED = "excluded"
    GAME = "game"           # ein Spiel ist vorn (macgames/wingames, Einstellung pause_while_gaming)
    FOCUS = "focus"         # ein Fokus hält die Aufnahme an (macfocus: Fokusfilter, winfocus: Fokus-Sitzung)
    NO_DISK = "no_disk"
    ERROR = "error"
    STOPPED = "stopped"


STATE_LABELS = {
    CaptureState.STARTING: "Startet …",
    CaptureState.RECORDING: "Aufnahme läuft",
    CaptureState.PAUSED: "Pausiert",
    CaptureState.LOCKED: "Bildschirm gesperrt",
    CaptureState.IDLE: "Inaktiv (keine Eingaben)",
    CaptureState.EXCLUDED: "Ausgeschlossene App aktiv",
    CaptureState.GAME: "Pausiert, Spiel läuft",
    CaptureState.FOCUS: "Pausiert durch Fokus",
    CaptureState.NO_DISK: "Zu wenig Speicherplatz",
    CaptureState.ERROR: "Fehler bei der Aufnahme",
    CaptureState.STOPPED: "Beendet",
}


# --------------------------------------------------------------------------- Bildverarbeitung

def downscale_for_diff(img: Image.Image, width: int = DIFF_WIDTH) -> Image.Image:
    gray = img.convert("L")
    height = max(1, round(gray.height * width / max(1, gray.width)))
    return gray.resize((width, height), Image.Resampling.BOX)


def frame_difference(a: Image.Image, b: Image.Image, pixel_delta: int = PIXEL_DELTA) -> float:
    """Anteil der Pixel (0..1), deren Helligkeit sich um mehr als pixel_delta unterscheidet."""
    if a.size != b.size or a.mode != b.mode:
        return 1.0
    hist = ImageChops.difference(a, b).histogram()
    total = a.width * a.height
    return sum(hist[pixel_delta + 1:]) / total if total else 1.0


class FrameDiff:
    """Merkt sich je Monitor das Vergleichsbild des zuletzt *gespeicherten* Frames."""

    def __init__(self, threshold: float, width: int = DIFF_WIDTH, pixel_delta: int = PIXEL_DELTA):
        self.threshold = threshold
        self.width = width
        self.pixel_delta = pixel_delta
        self._reference: dict[int, Image.Image] = {}

    def prepare(self, img: Image.Image) -> Image.Image:
        return downscale_for_diff(img, self.width)

    def ratio(self, monitor_id: int, small: Image.Image) -> float:
        ref = self._reference.get(monitor_id)
        if ref is None:
            return 1.0
        return frame_difference(ref, small, self.pixel_delta)

    def is_changed(self, monitor_id: int, small: Image.Image) -> tuple[bool, float]:
        r = self.ratio(monitor_id, small)
        return r > self.threshold, r

    def commit(self, monitor_id: int, small: Image.Image) -> None:
        self._reference[monitor_id] = small

    def reset(self, monitor_id: int | None = None) -> None:
        if monitor_id is None:
            self._reference.clear()
        else:
            self._reference.pop(monitor_id, None)


def encode_webp(img: Image.Image, max_width: int, quality: int) -> tuple[bytes, int, int]:
    if img.width > max_width:
        height = max(1, round(img.height * max_width / img.width))
        img = img.resize((max_width, height), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    # method=2 statt der Vorgabe 4: gemessen am 21.09.2026 an drei 1920x1200-Bildschirmfotos
    # 73 ms statt 182 ms pro Bild bei 3 % mehr Speicher. Bei drei Monitoren und einer Aufnahme
    # alle 5 s ist das der Unterschied zwischen 0,55 s und 0,22 s Rechenzeit je Zyklus.
    img.save(buf, "WEBP", quality=quality, method=WEBP_METHOD)
    return buf.getvalue(), img.width, img.height


def encode_png_gray(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("L").save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def shot_to_image(shot) -> Image.Image:
    """mss.ScreenShot (BGRA) -> PIL RGB ohne Python-seitige Konvertierung."""
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def black_out(img: Image.Image, mon: dict, rects) -> int:
    """Schwaerzt im Bild eines Monitors die Teile der Rechtecke (Bildschirmkoordinaten: links, oben, rechts,
    unten), die auf diesem Monitor liegen. Aendert `img` an Ort und Stelle; liefert die Zahl der Flaechen."""
    width, height = img.size
    sx = width / (mon.get("width") or width)
    sy = height / (mon.get("height") or height)
    draw = None
    count = 0
    for left, top, right, bottom in rects:
        # nach aussen runden: lieber ein Pixel mehr schwaerzen als eines zu wenig
        x0 = max(0, math.floor((left - mon["left"]) * sx))
        y0 = max(0, math.floor((top - mon["top"]) * sy))
        x1 = min(width, math.ceil((right - mon["left"]) * sx))
        y1 = min(height, math.ceil((bottom - mon["top"]) * sy))
        if x1 > x0 and y1 > y0:
            draw = draw or ImageDraw.Draw(img)
            draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=(0, 0, 0))
            count += 1
    return count


# --------------------------------------------------------------------------- Loop

class OcrSink(Protocol):
    def submit(self, entry_id: int, image_bytes: bytes) -> bool: ...


@dataclass
class OpenBlock:
    entry_id: int
    ts_start: int
    ts_end: int
    process_name: str
    window_title: str


class _CostLog:
    """Mac: misst den Aufwand der Aufnahme (CPU-Zeit dieses Threads je Takt, Vollbilder) und schreibt ihn alle
    COST_LOG_S Sekunden ins Protokoll - so lässt sich der Energiebedarf im Alltag nachprüfen. Kostet selbst nur
    zwei Uhrzeitabfragen je Takt."""

    def __init__(self, loop: "CaptureLoop"):
        self.loop = loop
        self.ticks = 0
        self.cpu = 0.0
        self.since = time.monotonic()
        self.entries = loop.entries_created
        self._last = time.thread_time()

    def after_tick(self) -> None:
        now_cpu = time.thread_time()
        self.cpu += now_cpu - self._last
        self._last = now_cpu
        self.ticks += 1
        elapsed = time.monotonic() - self.since
        if elapsed < self.loop.COST_LOG_S:
            return
        stored = self.loop.entries_created - self.entries
        log.info("Aufnahme-Aufwand: %d Takte in %.0f min, Ø %.1f ms CPU je Takt, %d Vollbilder gespeichert",
                 self.ticks, elapsed / 60, 1000 * self.cpu / max(1, self.ticks), stored)
        self.ticks, self.cpu, self.since, self.entries = 0, 0.0, time.monotonic(), self.loop.entries_created


class CaptureLoop(threading.Thread):
    """Erfassungs-Thread. Zustand fuer das Tray ueber `state` bzw. on_state-Callback."""

    # Am Mac zweistufig und energiesparend (siehe _capture_two_stage); unter Windows wie immer einstufig über mss
    TWO_STAGE = sys.platform == "darwin"
    BATTERY_INTERVAL_FACTOR = 2      # Mac im Akkubetrieb: halber Takt
    COST_LOG_S = 600                 # Mac: so oft eine Zeile zum Aufwand der Aufnahme ins Protokoll

    def __init__(self, cfg: Config, storage: Storage, ocr: OcrSink | None, stop_event: threading.Event,
                 *, on_state: Callable[[CaptureState, str], None] | None = None, start_delay: float = 2.0):
        super().__init__(name="capture", daemon=True)
        self.cfg = cfg
        self.storage = storage
        self.ocr = ocr
        self.stop_event = stop_event
        self.on_state = on_state
        self.start_delay = start_delay
        self.paused = False
        self.state = CaptureState.STARTING
        self.state_detail = ""
        self.frames_seen = 0
        self.entries_created = 0
        self.last_error: str | None = None
        self._diff = FrameDiff(cfg.change_threshold)
        self._blocks: dict[int, OpenBlock] = {}
        self._pending_extend: dict[int, int] = {}
        self._last_flush = time.monotonic()
        self._last_error_log = 0.0
        self._sct = None
        self._layout: tuple = ()   # Monitor-Anordnung, mit der self._sct angelegt wurde
        self._process_patterns = cfg.process_patterns()
        self._title_patterns = cfg.title_patterns()
        self._lock = threading.Lock()
        self._reset_requested = threading.Event()
        self._focus = None      # macfocus/winfocus.FocusWatcher, beim ersten Takt angelegt

    # ---- Steuerung -------------------------------------------------------
    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if paused:
            self._set_state(CaptureState.PAUSED)

    def request_reset(self) -> None:
        """Offene Bloecke beim naechsten Tick schliessen (z. B. nachdem Eintraege geloescht wurden).
        Threadsicher: wird nur als Flag gesetzt und im Capture-Thread ausgefuehrt."""
        self._reset_requested.set()

    def refresh_config(self) -> None:
        """Nach Konfigurationsaenderung: Deny-Listen und Schwellwert neu einlesen (Intervall wirkt beim naechsten Tick)."""
        self._process_patterns = self.cfg.process_patterns()
        self._title_patterns = self.cfg.title_patterns()
        self._diff.threshold = self.cfg.change_threshold

    def add_exclusion(self, process_name: str) -> None:
        """Fuegt zur Laufzeit einen Prozess zur Deny-Liste hinzu (Config wird vom Aufrufer gespeichert)."""
        import re

        pattern = re.escape(process_name)
        if pattern not in self.cfg.excluded_process_regex:
            self.cfg.excluded_process_regex.append(pattern)
        self._process_patterns = self.cfg.process_patterns()

    def current_foreground(self) -> winutil.WindowInfo | None:
        return winutil.foreground_window()

    # ---- Thread ----------------------------------------------------------
    def run(self) -> None:
        if self.stop_event.wait(self.start_delay):
            self._finish()
            return
        cost = _CostLog(self) if self.TWO_STAGE else None
        while not self.stop_event.is_set():
            started = time.monotonic()
            try:
                self.tick()
            except Exception as e:  # nie den Thread sterben lassen
                self._report_error(f"{type(e).__name__}: {e}")
            if cost is not None:
                cost.after_tick()
            interval = max(2, self.cfg.capture_interval_seconds)  # jede Runde lesen: Aenderungen wirken sofort
            if self.TWO_STAGE and winutil.on_battery():
                interval *= self.BATTERY_INTERVAL_FACTOR
            elapsed = time.monotonic() - started
            if self.stop_event.wait(max(0.5, interval - elapsed)):
                break
        self._finish()

    def _finish(self) -> None:
        self.flush_extends()
        self._close_blocks()
        self._close_screens()
        if self._focus is not None:
            self._focus.close()
        self._set_state(CaptureState.STOPPED)

    def _close_screens(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None

    def tick(self) -> None:
        now_ms = timeutil.now_ms()
        if self._reset_requested.is_set():
            self._reset_requested.clear()
            self._close_blocks()
        # Mac: den Fokusstand in jedem Takt abholen, auch in Pausen - so geht kein Wechsel verloren.
        # Windows: nur, wenn eine Fokus-Einstellung an ist (sonst gar kein Wächter, kein Abo).
        if self.TWO_STAGE:
            focus_reason = self._focus_pause_reason()
        elif sys.platform == "win32" and (self.cfg.pause_in_focus or self.cfg.record_only_in_focus):
            focus_reason = self._win_focus_pause_reason()
        else:
            focus_reason = ""
        if self.paused:
            self._suspend(CaptureState.PAUSED)
            return
        if sys.platform == "darwin" and not winutil.screen_capture_allowed():
            # Ohne Freigabe liefert macOS nur den Hintergrund - lieber klar melden als leere Bilder speichern
            from .maccapture import PERMISSION_MESSAGE

            self._suspend(CaptureState.ERROR, PERMISSION_MESSAGE)
            return
        if winutil.is_session_locked():
            self._suspend(CaptureState.LOCKED)
            return
        if winutil.idle_seconds() >= self.cfg.idle_pause_minutes * 60:
            self._suspend(CaptureState.IDLE)
            return
        if winutil.free_disk_bytes(self.storage.db_path) < self.cfg.min_free_disk_gb * 1024 ** 3:
            self._suspend(CaptureState.NO_DISK, "Aufnahme pausiert, bis wieder Speicherplatz frei ist")
            return
        if focus_reason:
            self._suspend(CaptureState.FOCUS, focus_reason)
            return
        # Auch wenn ein ausgeschlossenes Fenster vorn ist, laeuft die Aufnahme weiter - das Fenster wird geschwaerzt.
        fg = self.current_foreground()
        if self.cfg.pause_while_gaming and sys.platform in ("darwin", "win32"):
            # Ist ein Spiel vorn, wird gar nicht aufgenommen - kein Bildschirmfoto, kein Vollbild, keine OCR
            if sys.platform == "darwin":
                from .macgames import is_game
            else:
                from .wingames import is_game

            if is_game(fg):
                self._suspend(CaptureState.GAME, fg.process_name if fg else "Vollbild")
                return
        self._capture_all(fg, now_ms)
        self._maybe_flush()

    def _focus_pause_reason(self) -> str:
        """Mac: Grund, aus dem ein Fokus die Aufnahme gerade anhält (Fokusfilter, macfocus), sonst ""."""
        from . import macfocus

        if self._focus is None:
            self._focus = macfocus.FocusWatcher(data_dir() / macfocus.STATE_FILE)
        return macfocus.pause_reason(self._focus.poll(), self.cfg.record_only_in_focus)

    def _win_focus_pause_reason(self) -> str:
        """Windows: Grund, aus dem eine Fokus-Sitzung die Aufnahme gerade anhält (winfocus), sonst ""."""
        from . import winfocus

        if self._focus is None:
            self._focus = winfocus.FocusWatcher()
        return winfocus.pause_reason(self._focus.poll(), self.cfg.pause_in_focus, self.cfg.record_only_in_focus)

    # ---- Erfassung -------------------------------------------------------
    def _matches_deny(self, name: str, title: str) -> bool:
        # Laenge deckeln: Fenstertitel setzt jede App beliebig lang; das begrenzt den Worst Case beim Matchen
        # (die Muster sind zusaetzlich beim Laden der Config auf katastrophales Backtracking geprueft).
        name = (name or "")[:256]
        title = (title or "")[:512]
        return any(p.search(name) for p in self._process_patterns) or any(p.search(title) for p in self._title_patterns)

    def is_excluded(self, fg: winutil.WindowInfo) -> bool:
        return self._matches_deny(fg.process_name, fg.title)

    def _excluded_rects(self, fg: winutil.WindowInfo | None) -> list[tuple[int, int, int, int]]:
        """Rechtecke aller gerade sichtbaren ausgeschlossenen Fenster (samt ihrer Menues und Dialoge)."""
        rects = list(winutil.excluded_window_rects(self.is_excluded))
        if fg is not None and fg.rect not in rects and self.is_excluded(fg):
            rects.append(fg.rect)
        return rects

    def _screenshots(self) -> list[tuple[int, dict, Image.Image]]:
        if sys.platform == "darwin":
            return self._screenshots_mac()
        import mss
        import mss.exception

        layout = winutil.monitor_layout()
        if self._sct is not None and layout != self._layout:
            # mss liest die Monitore nur beim Anlegen ein. Ohne Neuanlegen fehlten nach dem Andocken die neuen
            # Monitore bis zum naechsten Programmstart, und abgesteckte wuerden schwarz weiter aufgenommen.
            log.info("Monitore geaendert (%d statt %d) - Aufnahme liest sie neu ein", len(layout), len(self._layout))
            self._close_screens()
            self._close_blocks()   # die Nummern gehoeren jetzt womoeglich zu anderen Bildschirmen
        if self._sct is None:
            self._sct = mss.mss()
            self._layout = layout
        try:
            monitors = self._sct.monitors[1:] or self._sct.monitors[:1]
            result = []
            for idx, mon in enumerate(monitors, start=1):
                shot = self._sct.grab(mon)
                result.append((idx, mon, shot_to_image(shot)))
            return result
        except mss.exception.ScreenShotError as e:
            self._close_screens()
            raise RuntimeError(f"Screenshot fehlgeschlagen: {e}") from e

    def _screenshots_mac(self) -> list[tuple[int, dict, Image.Image]]:
        """Am Mac: ScreenCaptureKit statt mss. Ausgeschlossene Fenster nimmt es gar nicht erst auf; geschwärzt wird
        trotzdem wie unter Windows (auch Fenster, die erst während der Aufnahme aufgehen)."""
        from . import maccapture

        monitors = winutil.monitors()
        layout = tuple((m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]) for m in monitors)
        if self._layout and layout != self._layout:
            log.info("Monitore geändert (%d statt %d) - Aufnahme liest sie neu ein", len(layout), len(self._layout))
            self._close_blocks()   # die Nummern gehören jetzt womöglich zu anderen Bildschirmen
        self._layout = layout
        return maccapture.grab_all(monitors, winutil.excluded_window_ids(self.is_excluded),
                                   max_width=self.cfg.max_image_width)

    def _window_for(self, mon: dict, fg: winutil.WindowInfo | None,
                    top: dict[int, winutil.WindowInfo]) -> winutil.WindowInfo | None:
        """Das fuer diesen Monitor massgebliche Fenster: das Vordergrundfenster, wenn es hier liegt,
        sonst das oberste sichtbare Fenster dieses Monitors."""
        if fg is not None and winutil.point_in_monitor(fg.center, mon):
            return fg
        return top.get(mon["monitor_id"])

    def _capture_all(self, fg: winutil.WindowInfo | None, now_ms: int) -> None:
        if self.TWO_STAGE:
            self._capture_two_stage(fg, now_ms)
            return
        # Ausgeschlossene Fenster VOR und NACH dem Bildschirmfoto ermitteln und beide Lagen schwaerzen: Wird so ein
        # Fenster genau waehrend der Aufnahme geoeffnet, verschoben oder vergroessert, ist es trotzdem bedeckt.
        # Mitgezaehlt werden auch verdeckte Fenster - jedes, das irgendwo sichtbar ist, nicht nur das vorderste.
        hidden = self._excluded_rects(fg)
        frames = self._screenshots()
        hidden += [r for r in self._excluded_rects(fg) if r not in hidden]
        self.frames_seen += len(frames)
        monitors = [{**mon, "monitor_id": monitor_id} for monitor_id, mon, _ in frames]
        # Oberstes Fenster je Monitor nur ermitteln, wenn ein Monitor das Vordergrundfenster NICHT enthaelt
        need_top = any(not (fg and winutil.point_in_monitor(fg.center, m)) for m in monitors)
        top = winutil.top_window_per_monitor(monitors) if need_top else {}
        blacked = 0
        for monitor_id, mon, img in frames:
            win = self._window_for({**mon, "monitor_id": monitor_id}, fg, top)
            process_name = win.process_name if win else ""
            title = win.title if win else ""
            exe_path = win.exe_path if win else None
            if win is not None and self.is_excluded(win):
                title = EXCLUDED_TITLE   # Programm bleibt erkennbar, der Titel (Seitenname, Datenbank ...) nicht
            # Schwaerzen, BEVOR das Bild verglichen, gespeichert oder an die Texterkennung gegeben wird
            blacked += black_out(img, mon, hidden)
            small = self._diff.prepare(img)
            changed, ratio = self._diff.is_changed(monitor_id, small)
            block = self._blocks.get(monitor_id)
            window_changed = (block is not None
                              and (block.process_name, block.window_title) != (process_name, title))
            too_old = block is not None and now_ms - block.ts_start >= self.cfg.max_block_ms
            if block is None or changed or window_changed or too_old:
                self._store_frame(monitor_id, img, small, now_ms, process_name, title, exe_path)
                log.debug("Monitor %d: neuer Eintrag (diff=%.3f, fenster=%s, alt=%s)", monitor_id, ratio,
                          window_changed, too_old)
            else:
                block.ts_end = now_ms
                self._pending_extend[block.entry_id] = now_ms
        self._set_state(CaptureState.RECORDING, BLACKED_DETAIL if blacked else "")

    # ---- Mac: zweistufig und energiesparend -------------------------------
    def _grab(self, monitors: list[dict], *, thumbnail: bool) -> list[tuple[int, dict, Image.Image]]:
        """Bildschirmfotos über ScreenCaptureKit - als Vorschaubild in Vergleichsbreite oder in Speichergröße.
        Ausgeschlossene Fenster nimmt ScreenCaptureKit gar nicht erst auf."""
        from . import maccapture

        return maccapture.grab_all(monitors, winutil.excluded_window_ids(self.is_excluded),
                                   width=self._diff.width if thumbnail else None, max_width=self.cfg.max_image_width)

    def _capture_two_stage(self, fg: winutil.WindowInfo | None, now_ms: int) -> None:
        """Wie _capture_all, aber in zwei Stufen, weil am Mac Energie vor allem anderen zählt:

        1. Je Monitor nur ein Vorschaubild in Vergleichsgröße (160 px breit; verkleinert hat schon die
           Grafikeinheit). Geschwärzt wird es wie jedes Bild VOR dem Vergleich.
        2. Nur Monitore mit neuem Inhalt, neuem Fenster oder zu altem Block werden in Speichergröße
           aufgenommen, geschwärzt, kodiert und - am Netzteil - an die Texterkennung gegeben.

        Meist ändert sich zwischen zwei Takten nichts: Dann kostet ein Takt ein paar Millisekunden statt eines
        Vollbilds mit Umrechnung. Im Akkubetrieb mit pausierter Texterkennung wird das Graustufen-PNG gar nicht
        erst erzeugt; die Texterkennung holt den Eintrag am Netzteil aus der Datenbank nach.
        Für jede Stufe gilt wie immer: ausgeschlossene Fenster vor UND nach dem Bildschirmfoto ermitteln.
        """
        monitors = winutil.monitors()
        layout = tuple((m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]) for m in monitors)
        if self._layout and layout != self._layout:
            log.info("Monitore geändert (%d statt %d) - Aufnahme liest sie neu ein", len(layout), len(self._layout))
            self._close_blocks()   # die Nummern gehören jetzt womöglich zu anderen Bildschirmen
        self._layout = layout
        monitors = [{**m, "monitor_id": i} for i, m in enumerate(monitors, start=1)]

        hidden = self._excluded_rects(fg)
        thumbs = self._grab(monitors, thumbnail=True)
        hidden += [r for r in self._excluded_rects(fg) if r not in hidden]
        self.frames_seen += len(thumbs)
        shown = [{**mon, "monitor_id": monitor_id} for monitor_id, mon, _ in thumbs]
        need_top = any(not (fg and winutil.point_in_monitor(fg.center, m)) for m in shown)
        top = winutil.top_window_per_monitor(shown) if need_top else {}
        due: dict[int, tuple] = {}
        blacked = 0
        for monitor_id, mon, thumb in thumbs:
            win = self._window_for({**mon, "monitor_id": monitor_id}, fg, top)
            process_name = win.process_name if win else ""
            title = win.title if win else ""
            exe_path = win.exe_path if win else None
            if win is not None and self.is_excluded(win):
                title = EXCLUDED_TITLE
            blacked += black_out(thumb, mon, hidden)
            small = thumb.convert("L") if thumb.width == self._diff.width else self._diff.prepare(thumb)
            changed, ratio = self._diff.is_changed(monitor_id, small)
            block = self._blocks.get(monitor_id)
            window_changed = (block is not None
                              and (block.process_name, block.window_title) != (process_name, title))
            too_old = block is not None and now_ms - block.ts_start >= self.cfg.max_block_ms
            if block is None or changed or window_changed or too_old:
                due[monitor_id] = (small, process_name, title, exe_path)
                log.debug("Monitor %d: neuer Eintrag (diff=%.3f, fenster=%s, alt=%s)", monitor_id, ratio,
                          window_changed, too_old)
            else:
                block.ts_end = now_ms
                self._pending_extend[block.entry_id] = now_ms
        if due:
            hidden = self._excluded_rects(fg)
            frames = self._grab([m for m in monitors if m["monitor_id"] in due], thumbnail=False)
            hidden += [r for r in self._excluded_rects(fg) if r not in hidden]
            submit_ocr = not (self.cfg.ocr_pause_on_battery and winutil.on_battery())
            for monitor_id, mon, img in frames:
                if monitor_id not in due:
                    continue
                small, process_name, title, exe_path = due[monitor_id]
                # Schwärzen, BEVOR das Bild gespeichert oder an die Texterkennung gegeben wird
                blacked += black_out(img, mon, hidden)
                self._store_frame(monitor_id, img, small, now_ms, process_name, title, exe_path,
                                  submit_ocr=submit_ocr)
        self._set_state(CaptureState.RECORDING, BLACKED_DETAIL if blacked else "")

    def _store_frame(self, monitor_id: int, img: Image.Image, small: Image.Image, now_ms: int,
                     process_name: str, title: str, exe_path: str | None, *, submit_ocr: bool = True) -> None:
        old = self._blocks.get(monitor_id)
        if old is not None:
            self._pending_extend[old.entry_id] = max(old.ts_end, self._pending_extend.get(old.entry_id, 0))
        webp, w, h = encode_webp(img, self.cfg.max_image_width, self.cfg.webp_quality)
        entry_id = self.storage.insert_entry(
            ts_start=now_ms, ts_end=now_ms, monitor_id=monitor_id, process_name=process_name,
            window_title=title, exe_path=exe_path, width=w, height=h, webp=webp)
        self.entries_created += 1
        self._diff.commit(monitor_id, small)
        self._blocks[monitor_id] = OpenBlock(entry_id, now_ms, now_ms, process_name, title)
        if self.ocr is not None and submit_ocr:
            if not self.ocr.submit(entry_id, encode_png_gray(img)):
                log.debug("OCR-Queue voll, Eintrag %d wird spaeter nachgeholt", entry_id)

    # ---- Puffer / Zustand ------------------------------------------------
    def _maybe_flush(self) -> None:
        if (time.monotonic() - self._last_flush >= EXTEND_FLUSH_SECONDS
                or len(self._pending_extend) >= EXTEND_FLUSH_MAX):
            self.flush_extends()

    def flush_extends(self) -> None:
        if not self._pending_extend:
            self._last_flush = time.monotonic()
            return
        updates, self._pending_extend = self._pending_extend, {}
        try:
            self.storage.extend_entries(updates)
        except Exception as e:
            self._report_error(f"ts_end-Update fehlgeschlagen: {e}")
        self._last_flush = time.monotonic()

    def _close_blocks(self) -> None:
        for block in self._blocks.values():
            self._pending_extend[block.entry_id] = max(block.ts_end, self._pending_extend.get(block.entry_id, 0))
        self._blocks.clear()
        self._diff.reset()
        self.flush_extends()

    def _suspend(self, state: CaptureState, detail: str = "") -> None:
        if self._blocks:
            self._close_blocks()
        self._set_state(state, detail)

    def _set_state(self, state: CaptureState, detail: str = "") -> None:
        with self._lock:
            if state == self.state and detail == self.state_detail:
                return
            self.state, self.state_detail = state, detail
        log.info("Aufnahmezustand: %s%s", state.value, f" ({detail})" if detail and state != CaptureState.EXCLUDED else "")
        if self.on_state:
            try:
                self.on_state(state, detail)
            except Exception:
                log.debug("on_state-Callback fehlgeschlagen", exc_info=True)

    def _report_error(self, message: str) -> None:
        self.last_error = message
        now = time.monotonic()
        if now - self._last_error_log > ERROR_LOG_INTERVAL:
            log.warning("Aufnahmefehler: %s", message)
            self._last_error_log = now
        self._set_state(CaptureState.ERROR, message)
