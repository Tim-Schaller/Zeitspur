"""Mac-Gegenstück zu winutil: dieselben Funktionen mit denselben Rückgabeformen.

winutil.py bindet diese Namen am Ende unter macOS ein (Plattform-Weiche). Aufrufer importieren weiter winutil,
Tests ersetzen weiter winutil.<name> - unter Windows ändert sich nichts.

Koordinaten: Fensterrahmen (CGWindowListCopyWindowInfo) und Monitore (CGDisplayBounds) kommen in Punkten im
globalen Bildschirmraum (Ursprung oben links am Hauptbildschirm, y nach unten). Bildschirmfotos haben Pixel
(Retina: doppelt so viele). capture.black_out rechnet über Monitorgröße und Bildgröße um.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import select
import socket
import tempfile
import threading
from pathlib import Path

log = logging.getLogger(__name__)

__all__ = [
    "set_dpi_awareness", "is_session_locked", "idle_seconds", "on_battery", "apps_use_dark_theme",
    "set_clipboard_text", "resolved_path", "container_shadow", "foreground_window", "top_window_per_monitor",
    "excluded_window_rects", "excluded_window_ids", "window_list", "monitor_layout", "monitors",
    "lower_process_priority", "set_thread_low_priority", "set_thread_background_mode", "SingleInstance",
    "create_event", "signal_event", "wait_for_events", "close_handle", "message_box", "ensure_window_on_screen",
    "screen_capture_allowed", "request_screen_capture_access", "SCREEN_CAPTURE_SETTINGS_URL", "open_external",
    "open_screen_capture_settings",
]

# Fenster dieser Prozesse sind Teil des Systems (Menüleiste, Dock, Mitteilungen) und nie "das Fenster" einer App.
# WindowManager zeichnet die Griffe zwischen gekachelten Fenstern ("Tiling Handle Window") und den Stage Manager -
# schmale Flächen ganz oben, die sonst jedem Monitor, den sie berühren, als oberstes Fenster zugeordnet würden.
SYSTEM_OWNERS = frozenset({"Window Server", "Dock", "Mitteilungszentrale", "Notification Center", "Kontrollzentrum",
                           "Control Center", "SystemUIServer", "Spotlight", "loginwindow", "screencaptureui",
                           "WindowManager"})
NORMAL_LAYER = 0          # kCGNormalWindowLevel: gewöhnliche App-Fenster
MAX_POPUP_LAYER = 1000    # Menüs (101), Popups, schwebende Fenster; darüber liegen Bildschirmschoner und Cursor
MIN_SIDE = 8              # kleinere "Fenster" sind Hilfsflächen ohne Inhalt
SCREEN_CAPTURE_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"


# --------------------------------------------------------------------------- DPI / Darstellung

def set_dpi_awareness() -> bool:
    """Am Mac nicht nötig: Bildschirmfotos kommen ohnehin in voller Pixelauflösung."""
    return False


def apps_use_dark_theme() -> bool:
    """Systemeinstellung "Erscheinungsbild: Dunkel"."""
    try:
        from Foundation import NSUserDefaults

        return str(NSUserDefaults.standardUserDefaults().stringForKey_("AppleInterfaceStyle") or "") == "Dark"
    except Exception:
        return False


def set_clipboard_text(text: str, attempts: int = 10) -> None:
    from AppKit import NSPasteboard, NSPasteboardTypeString

    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    if not board.setString_forType_(text, NSPasteboardTypeString):
        raise RuntimeError("Die Zwischenablage konnte nicht beschrieben werden.")


# --------------------------------------------------------------------------- Sitzung / Leerlauf / Strom

def is_session_locked() -> bool:
    """True bei Sperrbildschirm, wenn ein anderer Benutzer am Bildschirm ist (schneller Benutzerwechsel) oder
    alle Bildschirme schlafen - dann gibt es nichts aufzunehmen."""
    try:
        import Quartz

        info = Quartz.CGSessionCopyCurrentDictionary()
        if info is None:
            return True     # keine grafische Sitzung (z. B. per SSH)
        if bool(info.get("CGSSessionScreenIsLocked", False)) or not bool(info.get("kCGSSessionOnConsoleKey", True)):
            return True
        displays = _active_displays()     # schlafende Bildschirme fehlen hier ganz
        return not displays or all(Quartz.CGDisplayIsAsleep(d) for d in displays)
    except Exception:
        log.debug("Sitzungszustand nicht lesbar", exc_info=True)
        return False


def idle_seconds() -> float:
    """Sekunden seit der letzten Maus-/Tastatureingabe (wie HIDIdleTime, ohne Eingabeüberwachungs-Freigabe)."""
    try:
        import Quartz

        return float(Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGAnyInputEventType))
    except Exception:
        return 0.0


_iokit = None
_cf = None


def _power_libs():
    global _iokit, _cf
    if _iokit is None:
        _iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        _cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        _iokit.IOPSCopyPowerSourcesInfo.restype = ctypes.c_void_p
        _iokit.IOPSGetProvidingPowerSourceType.restype = ctypes.c_void_p
        _iokit.IOPSGetProvidingPowerSourceType.argtypes = [ctypes.c_void_p]
        _cf.CFRelease.argtypes = [ctypes.c_void_p]
        _cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        _cf.CFStringGetCString.restype = ctypes.c_bool
    return _iokit, _cf


def on_battery() -> bool:
    """True im Akkubetrieb (IOPSGetProvidingPowerSourceType liefert "Battery Power"). Bei Unklarheit False."""
    try:
        iokit, cf = _power_libs()
        blob = iokit.IOPSCopyPowerSourcesInfo()
        if not blob:
            return False
        try:
            source = iokit.IOPSGetProvidingPowerSourceType(blob)   # gehört dem Blob, nicht freigeben
            if not source:
                return False
            buf = ctypes.create_string_buffer(64)
            if not cf.CFStringGetCString(source, buf, len(buf), 0x08000100):   # kCFStringEncodingUTF8
                return False
            return buf.value.decode("utf-8") == "Battery Power"
        finally:
            cf.CFRelease(blob)
    except Exception:
        log.debug("Stromquelle nicht lesbar", exc_info=True)
        return False


# --------------------------------------------------------------------------- App-Container (gibt es am Mac nicht)

def resolved_path(path: Path) -> str | None:
    return None


def container_shadow(path: Path, *, probe: bool = False) -> str | None:
    """Unter Windows: Umleitung in einen MSIX-Container. Zeitspur läuft am Mac nicht in einer Sandbox."""
    return None


# --------------------------------------------------------------------------- Fenster

def _active_displays() -> list[int]:
    import Quartz

    err, ids, count = Quartz.CGGetActiveDisplayList(32, None, None)
    if err:
        return []
    return list(ids[:count])


def monitors() -> list[dict]:
    """Aktive Bildschirme in der Reihenfolge des Systems: left/top/width/height in Punkten, dazu Pixelgröße."""
    import Quartz

    result = []
    for display in _active_displays():
        b = Quartz.CGDisplayBounds(display)
        mode = Quartz.CGDisplayCopyDisplayMode(display)
        px_w = int(Quartz.CGDisplayModeGetPixelWidth(mode)) if mode else 0
        px_h = int(Quartz.CGDisplayModeGetPixelHeight(mode)) if mode else 0
        result.append({"left": int(round(b.origin.x)), "top": int(round(b.origin.y)),
                       "width": int(round(b.size.width)), "height": int(round(b.size.height)),
                       "display_id": int(display), "pixel_width": px_w, "pixel_height": px_h})
    return result


def monitor_layout() -> tuple[tuple[int, int, int, int], ...]:
    """Lage aller Monitore (links, oben, rechts, unten) in Punkten. Ändert sich beim An- und Abstecken, bei
    Auflösung und Anordnung - billig genug, um es vor jeder Aufnahme zu prüfen."""
    try:
        return tuple((m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]) for m in monitors())
    except Exception:
        return ()


def window_list() -> list[dict]:
    """Alle sichtbaren Fenster, oberstes zuerst: id, pid, owner, title (ohne Bildschirmaufnahme-Freigabe leer),
    layer, alpha, rect (links, oben, rechts, unten in Punkten)."""
    import Quartz

    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    raw = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
    result = []
    for w in raw:
        b = w.get(Quartz.kCGWindowBounds)
        if not b:
            continue
        left, top = int(b.get("X", 0)), int(b.get("Y", 0))
        right, bottom = left + int(b.get("Width", 0)), top + int(b.get("Height", 0))
        result.append({
            "id": int(w.get(Quartz.kCGWindowNumber, 0)),
            "pid": int(w.get(Quartz.kCGWindowOwnerPID, 0)),
            "owner": str(w.get(Quartz.kCGWindowOwnerName) or ""),
            "title": str(w.get(Quartz.kCGWindowName) or ""),
            "layer": int(w.get(Quartz.kCGWindowLayer, 0)),
            "alpha": float(w.get(Quartz.kCGWindowAlpha, 1.0)),
            "rect": (left, top, right, bottom),
        })
    try:
        _mark_private(result)
    except Exception:
        log.debug("Private Fenster nicht prüfbar", exc_info=True)
    return result


_bundle_cache: dict[int, str | None] = {}
_detector = None


def _bundle_id(pid: int) -> str | None:
    if pid not in _bundle_cache:
        bundle = None
        try:
            from AppKit import NSRunningApplication

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            bundle = str(app.bundleIdentifier()) if app is not None and app.bundleIdentifier() else None
        except Exception:
            pass
        if len(_bundle_cache) > 512:
            _bundle_cache.clear()
        _bundle_cache[pid] = bundle
    return _bundle_cache[pid]


def _mark_private(windows: list[dict]) -> None:
    """Private Browserfenster (macbrowsers) bekommen ihre Kennung wie unter Windows ans Ende des Titels - so
    greifen die Ausschlussregeln (".*InPrivate.*", ".*Inkognito.*")."""
    global _detector
    from . import macbrowsers

    if _detector is None:
        _detector = macbrowsers.PrivateWindowDetector()
    candidates = [w for w in windows if w["layer"] == NORMAL_LAYER and w["title"]
                  and _bundle_id(w["pid"]) in macbrowsers.CHROMIUM_BROWSERS]
    if not candidates:
        return
    private = _detector.private_ids(candidates, _bundle_id)
    for w in candidates:
        if w["id"] in private:
            w["title"] = f'{w["title"]} {macbrowsers.CHROMIUM_BROWSERS[_bundle_id(w["pid"])]}'


def _is_content_window(w: dict) -> bool:
    l, t, r, b = w["rect"]
    return (0 <= w["layer"] <= MAX_POPUP_LAYER and w["alpha"] > 0.0 and r - l >= MIN_SIDE and b - t >= MIN_SIDE
            and w["owner"] not in SYSTEM_OWNERS)


_app_cache: dict[tuple[int, str], tuple[str, str | None]] = {}
_app_cache_lock = threading.Lock()


def _app_info(pid: int, owner: str) -> tuple[str, str | None]:
    """Programmname und Pfad (das .app-Paket, sonst die ausführbare Datei) zu einer Prozess-Id."""
    with _app_cache_lock:
        hit = _app_cache.get((pid, owner))
    if hit is not None:
        return hit
    name, path = owner, None
    try:
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            name = str(app.localizedName() or owner or "")
            url = app.bundleURL() or app.executableURL()
            path = str(url.path()) if url is not None else None
    except Exception:
        log.debug("App zu pid %d nicht ermittelbar", pid, exc_info=True)
    if path is None:
        try:
            import psutil

            proc = psutil.Process(pid)
            name = name or proc.name()
            path = proc.exe()
        except Exception:
            pass
    info = (name or owner or "", path)
    with _app_cache_lock:
        if len(_app_cache) > 512:
            _app_cache.clear()
        _app_cache[(pid, owner)] = info
    return info


def _window_info(w: dict):
    from .winutil import WindowInfo

    name, path = _app_info(w["pid"], w["owner"])
    return WindowInfo(hwnd=w["id"], title=w["title"], pid=w["pid"], process_name=name, exe_path=path,
                      rect=w["rect"])


def _frontmost_pid() -> int:
    try:
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app is not None else 0
    except Exception:
        return 0


def foreground_window():
    """Das vorderste Fenster der aktiven App (sonst das oberste gewöhnliche Fenster überhaupt)."""
    try:
        windows = [w for w in window_list() if w["layer"] == NORMAL_LAYER and _is_content_window(w)]
    except Exception:
        log.debug("Fensterliste nicht lesbar", exc_info=True)
        return None
    pid = _frontmost_pid()
    for w in windows:
        if w["pid"] == pid:
            return _window_info(w)
    if pid:
        # Aktive App ohne sichtbares Fenster (z. B. Finder mit leerem Schreibtisch): App ohne Rahmen
        from .winutil import WindowInfo

        name, path = _app_info(pid, "")
        if name:
            return WindowInfo(hwnd=0, title="", pid=pid, process_name=name, exe_path=path, rect=(0, 0, 0, 0))
    return _window_info(windows[0]) if windows else None


def top_window_per_monitor(monitors: list[dict]) -> dict:
    """Je Monitor (dict mit monitor_id/left/top/width/height) das oberste sichtbare gewöhnliche Fenster."""
    from .winutil import assign_top_windows

    if not monitors:
        return {}
    try:
        windows = {w["id"]: w for w in window_list() if w["layer"] == NORMAL_LAYER and _is_content_window(w)}
    except Exception:
        return {}
    order = [(wid, w["rect"]) for wid, w in windows.items()]
    return assign_top_windows(order, monitors, lambda wid, rect: _window_info(windows[wid]))


COVER_MARGIN = 24   # Punkte: abgerundete Ecken und Schatten moderner Mac-Fenster


def _cover_rect(w: dict) -> tuple[int, int, int, int] | None:
    """Fläche, die ein Fenster sicher verdeckt - oder None. Vorsichtig: nur gewöhnliche, betitelte, voll deckende
    Fenster, nach innen verkleinert. Durchscheinende Seitenleisten erkennt macOS nicht; die eigentliche Sicherheit
    kommt am Mac aber ohnehin aus der Aufnahme selbst: ausgeschlossene Fenster nimmt ScreenCaptureKit gar nicht
    erst auf (maccapture.grab_all). Das Schwärzen zeigt nur, wo sie liegen - und fängt Fenster ab, die genau
    während der Aufnahme aufgehen."""
    if w["layer"] != NORMAL_LAYER or w["alpha"] < 1.0 or not w["title"]:
        return None
    l, t, r, b = w["rect"]
    rect = (l + COVER_MARGIN, t + COVER_MARGIN, r - COVER_MARGIN, b - COVER_MARGIN)
    return rect if rect[2] > rect[0] and rect[3] > rect[1] else None


def _excluded_selection(is_excluded):
    """(Fensterliste, ausgeschlossene Ids). Eigene Fenster ohne Titel (Menüs, Vorschlagslisten, Blätter,
    "Sichern unter") gelten als Teil des vordersten betitelten Fensters derselben App - ist das ausgeschlossen,
    sind sie es auch (wie GA_ROOTOWNER unter Windows)."""
    windows = [w for w in window_list() if _is_content_window(w)]
    owner_of: dict[int, int] = {}
    for w in windows:
        if w["title"] and w["layer"] == NORMAL_LAYER and w["pid"] not in owner_of:
            owner_of[w["pid"]] = w["id"]
    by_id = {w["id"]: w for w in windows}
    verdict: dict[int, bool] = {}

    def excluded(wid: int) -> bool:
        if wid not in verdict:
            verdict[wid] = bool(is_excluded(_window_info(by_id[wid])))
        return verdict[wid]

    ids: set[int] = set()
    for w in windows:
        root = 0 if w["title"] else owner_of.get(w["pid"], 0)
        if excluded(w["id"]) or (root and root != w["id"] and excluded(root)):
            ids.add(w["id"])
    return windows, ids


def excluded_window_ids(is_excluded) -> set[int]:
    """Fensternummern aller sichtbaren ausgeschlossenen Fenster samt ihrer Popups (für ScreenCaptureKit)."""
    try:
        return _excluded_selection(is_excluded)[1]
    except Exception:
        log.debug("Fensterliste nicht lesbar", exc_info=True)
        return set()


def excluded_window_rects(is_excluded) -> list[tuple[int, int, int, int]]:
    """Bildschirmrechtecke (Punkte), die geschwärzt werden müssen - ohne die Teile, die betitelte Fenster davor
    sicher verdecken. Siehe winutil.excluded_window_rects."""
    from .winutil import subtract_rects

    try:
        windows, ids = _excluded_selection(is_excluded)
    except Exception:
        log.debug("Fensterliste nicht lesbar", exc_info=True)
        return []
    result: list[tuple[int, int, int, int]] = []
    for i, w in enumerate(windows):
        if w["id"] in ids:
            holes = [c for front in windows[:i] if front["id"] not in ids and (c := _cover_rect(front)) is not None]
            result.extend(subtract_rects(w["rect"], holes))
    return result


# --------------------------------------------------------------------------- Bildschirmaufnahme-Freigabe

def screen_capture_allowed() -> bool:
    """Hat dieses Programm die Freigabe "Bildschirm- und Systemaudioaufnahme"? Fragt nicht nach."""
    try:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return False


def request_screen_capture_access() -> bool:
    """Bittet macOS um die Freigabe: Beim ersten Mal erscheint der Systemdialog, und Zeitspur steht danach in den
    Systemeinstellungen in der Liste - man muss es dort nur noch einschalten, nicht von Hand hinzufügen. Läuft
    im Hauptthread (aus einem Nebenthread ignoriert macOS die Anfrage). Wirksam erst nach einem Neustart."""
    def ask() -> bool:
        try:
            import Quartz

            return bool(Quartz.CGRequestScreenCaptureAccess())
        except Exception:
            log.debug("Freigabe nicht anfragbar", exc_info=True)
            return False

    if threading.current_thread() is threading.main_thread():
        return ask()
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(ask)
    except Exception:
        log.debug("Freigabe nicht anfragbar", exc_info=True)
    return False


def open_screen_capture_settings() -> None:
    """Freigabe anfragen und die Systemeinstellungen direkt bei "Bildschirm- & Systemaudioaufnahme" öffnen."""
    from . import winutil   # über winutil, damit Tests (und ihre Sperre gegen echtes Öffnen) greifen

    winutil.request_screen_capture_access()
    winutil.open_external(SCREEN_CAPTURE_SETTINGS_URL)


# --------------------------------------------------------------------------- Prioritäten

QOS_CLASS_UTILITY = 0x11
QOS_CLASS_BACKGROUND = 0x09
_libc = None


def _set_qos(qos: int) -> None:
    global _libc
    try:
        if _libc is None:
            _libc = ctypes.CDLL(ctypes.util.find_library("System") or "/usr/lib/libSystem.B.dylib")
            _libc.pthread_set_qos_class_self_np.argtypes = [ctypes.c_uint, ctypes.c_int]
        if _libc.pthread_set_qos_class_self_np(qos, 0) != 0:
            log.debug("QoS-Klasse %#x nicht gesetzt", qos)
    except Exception:
        log.debug("QoS-Klasse nicht setzbar", exc_info=True)


def lower_process_priority() -> None:
    try:
        os.setpriority(os.PRIO_PROCESS, 0, max(os.getpriority(os.PRIO_PROCESS, 0), 5))
    except Exception:
        log.debug("Prozesspriorität konnte nicht gesenkt werden", exc_info=True)


def set_thread_low_priority() -> None:
    """Rechenarbeit (Texterkennung): QoS "utility". Nicht "background" - das parkt den Thread auf den Sparkernen
    (unter Windows war dieselbe Seite so fast dreimal langsamer, siehe winutil.set_thread_low_priority)."""
    _set_qos(QOS_CLASS_UTILITY)


def set_thread_background_mode() -> None:
    """E/A-lastige Wartung, die beliebig lange dauern darf: QoS "background"."""
    _set_qos(QOS_CLASS_BACKGROUND)


# --------------------------------------------------------------------------- Einzelinstanz / IPC

_CS_DARWIN_USER_TEMP_DIR = 65537


def _user_temp_dir() -> str:
    """Der benutzereigene temporäre Ordner (/var/folders/.../T, nur für dieses Konto zugänglich) - unabhängig
    von $TMPDIR. Sonst sähen sich zwei Instanzen mit verschiedenem $TMPDIR (Terminal, launchd) nicht."""
    try:
        path = os.confstr(_CS_DARWIN_USER_TEMP_DIR)
        if path:
            return path
    except (OSError, ValueError):
        pass
    return tempfile.gettempdir()


def _runtime_path(name: str, suffix: str) -> str:
    base = name.rsplit("\\", 1)[-1]
    return os.path.join(_user_temp_dir(), f"{base}{suffix}")


class SingleInstance:
    """Dateisperre (flock) statt benanntem Mutex; der Kernel gibt sie frei, wenn der Prozess endet."""

    def __init__(self, name: str = "Local\\Zeitspur.Service"):
        self.name = name
        self._fd: int | None = None

    def acquire(self) -> bool:
        import fcntl

        fd = os.open(_runtime_path(self.name, ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            finally:
                self._fd = None


class _Event:
    """Benanntes Auto-Reset-Event: ein Unix-Datagramm-Socket; Signalisieren schickt ein Byte, Warten liest es."""

    def __init__(self, name: str):
        self.path = _runtime_path(name, ".sock")
        try:
            os.unlink(self.path)    # Überbleibsel eines abgestürzten Laufs - nur der Instanzhalter legt an
        except FileNotFoundError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.bind(self.path)
        os.chmod(self.path, 0o600)
        self.sock.setblocking(False)

    def fileno(self) -> int:
        return self.sock.fileno()

    def drain(self) -> None:
        try:
            while self.sock.recv(16):
                pass
        except (BlockingIOError, OSError):
            pass

    def close(self) -> None:
        try:
            self.sock.close()
        finally:
            try:
                os.unlink(self.path)
            except OSError:
                pass


def create_event(name: str) -> _Event:
    return _Event(name)


def signal_event(name: str) -> bool:
    """Setzt das Event einer laufenden Instanz. False, wenn es (noch) nicht existiert."""
    path = _runtime_path(name, ".sock")
    if not os.path.exists(path):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(b"1", path)
        return True
    except OSError:
        return False


def wait_for_events(handles: list, timeout_ms: int) -> int | None:
    """Wartet auf eines der Events; liefert dessen Index oder None bei Timeout."""
    ready, _, _ = select.select(handles, [], [], max(0, timeout_ms) / 1000.0)
    for idx, handle in enumerate(handles):
        if handle in ready:
            handle.drain()
            return idx
    return None


def close_handle(handle) -> None:
    try:
        handle.close()
    except Exception:
        pass


# --------------------------------------------------------------------------- Öffnen

def open_external(target: str) -> None:
    """Ordner im Finder, Datei oder https-Adresse im Standardprogramm öffnen (Gegenstück zu os.startfile)."""
    import subprocess

    target = str(target)
    if target.startswith("-"):
        raise ValueError("Ungültiges Ziel")
    try:
        subprocess.run(["/usr/bin/open", target], check=True, timeout=30,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.SubprocessError as e:
        raise OSError(f"Öffnen fehlgeschlagen: {e}") from e


# --------------------------------------------------------------------------- Meldungen

IDOK, IDCANCEL, IDRETRY, IDYES, IDNO = 1, 2, 4, 6, 7
# Knopfsätze wie bei MessageBoxW (flags & 0x0F): Beschriftung und Rückgabewert, der erste ist die Vorgabe
_BUTTONS = {
    0x00: (("OK", IDOK),),
    0x01: (("OK", IDOK), ("Abbrechen", IDCANCEL)),
    0x04: (("Ja", IDYES), ("Nein", IDNO)),
    0x05: (("Wiederholen", IDRETRY), ("Abbrechen", IDCANCEL)),
}


def _buttons(flags: int):
    return _BUTTONS.get(flags & 0x0F, _BUTTONS[0x00])


def message_box(text: str, title: str = "Zeitspur", flags: int = 0x40) -> int:
    """Meldung wie MessageBoxW (MB_ICONERROR=0x10, MB_ICONWARNING=0x30, MB_ICONINFORMATION=0x40; Knöpfe MB_OK,
    MB_OKCANCEL, MB_YESNO, MB_RETRYCANCEL) mit denselben Rückgabewerten. Im Hauptthread als NSAlert, sonst über
    osascript (blockiert nie die Oberfläche)."""
    if threading.current_thread() is threading.main_thread():
        try:
            return _alert(text, title, flags)
        except Exception:
            log.debug("NSAlert nicht möglich", exc_info=True)
    return _osascript_dialog(text, title, flags)


def _alert(text: str, title: str, flags: int) -> int:
    from AppKit import (NSAlert, NSAlertFirstButtonReturn, NSAlertStyleCritical, NSAlertStyleInformational,
                        NSAlertStyleWarning, NSApplication, NSApplicationActivationPolicyAccessory)

    app = NSApplication.sharedApplication()
    if app.activationPolicy() != 0:     # nicht "regular": ohne Dock-Symbol bleiben
        app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    alert = NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_(text)
    icon = flags & 0x70
    alert.setAlertStyle_(NSAlertStyleCritical if icon == 0x10 else NSAlertStyleWarning if icon == 0x30
                         else NSAlertStyleInformational)
    buttons = _buttons(flags)
    for label, _ in buttons:
        alert.addButtonWithTitle_(label)
    app.activateIgnoringOtherApps_(True)
    index = int(alert.runModal()) - int(NSAlertFirstButtonReturn)
    return buttons[index][1] if 0 <= index < len(buttons) else buttons[-1][1]


def osascript_command(statement: str, *args: str) -> list[str]:
    """Aufruf von osascript, der Texte als Argumente übergibt (im Skript `item 1 of argv` ...). Nie über
    `system attribute`: Umgebungsvariablen liest AppleScript als MacRoman, aus „Schlüssel“ würde „Schl√ºssel“.
    Argumente kommen als UTF-8 an und landen auch nie im Skripttext (keine Anführungszeichen-Fallen)."""
    return ["/usr/bin/osascript", "-e", "on run argv", "-e", statement, "-e", "end run", "--", *args]


def _osascript_dialog(text: str, title: str, flags: int) -> int:
    import subprocess

    icon = flags & 0x70
    icon_name = "stop" if icon == 0x10 else "caution" if icon == 0x30 else "note"
    buttons = _buttons(flags)
    labels = ", ".join(f'"{label}"' for label, _ in reversed(buttons))   # rechts steht die Vorgabe
    try:
        out = subprocess.run(osascript_command(
            f'display dialog (item 1 of argv) with title (item 2 of argv) '
            f'buttons {{{labels}}} default button "{buttons[0][0]}" with icon {icon_name}', text, title),
            capture_output=True, text=True, timeout=3600)
    except Exception:
        log.debug("osascript-Dialog fehlgeschlagen", exc_info=True)
        return buttons[-1][1]
    answer = (out.stdout or "").strip().rsplit(":", 1)[-1]
    for label, value in buttons:
        if answer == label:
            return value
    return buttons[-1][1]   # abgebrochen (Esc) = letzter Knopf: Nein/Abbrechen


def ensure_window_on_screen(title: str) -> bool:
    """Holt ein Fenster zurück, das außerhalb aller Bildschirme liegt (z. B. nach dem Abdocken).
    Muss im Hauptthread laufen (AppKit); aus anderen Threads wird es dorthin weitergereicht."""
    if threading.current_thread() is not threading.main_thread():
        try:
            from PyObjCTools import AppHelper

            AppHelper.callAfter(ensure_window_on_screen, title)
        except Exception:
            pass
        return False
    try:
        from AppKit import NSApplication, NSScreen
        from Foundation import NSIntersectionRect, NSMakeRect

        for window in NSApplication.sharedApplication().windows():
            if str(window.title() or "") != title or not window.isVisible() or window.isMiniaturized():
                continue
            frame = window.frame()
            for screen in NSScreen.screens():
                hit = NSIntersectionRect(frame, screen.visibleFrame())
                if hit.size.width > 80 and hit.size.height > 40:
                    return False
            work = NSScreen.mainScreen().visibleFrame()
            width, height = max(200.0, frame.size.width), max(200.0, frame.size.height)
            x = work.origin.x + max(0.0, (work.size.width - width) / 2)
            y = work.origin.y + max(0.0, (work.size.height - height) / 2)
            window.setFrame_display_(NSMakeRect(x, y, width, height), True)
            log.info("Fenster lag außerhalb der Bildschirme und wurde zurückgeholt (%d,%d)", x, y)
            return True
    except Exception:
        log.debug("Fensterposition konnte nicht geprüft werden", exc_info=True)
    return False
