"""Spiele unter Windows erkennen: Ist ein Spiel vorn, pausiert die Aufnahme (Einstellung pause_while_gaming).

Wie am Mac (macgames.py): Im Spiel ändert sich das Bild in jedem Takt - Zeitspur würde ständig Vollbilder
speichern und erkennen, für Bilder, die später niemand sucht, und dem Spiel womöglich Rechenzeit nehmen.
Pausiert wird nur, solange das Spiel vorn ist.

Als Spiel gilt das vorderste Fenster, wenn
1. Windows ein Direct3D-Vollbild meldet (SHQueryUserNotificationState: QUNS_RUNNING_D3D_FULL_SCREEN) - so
   erkennt Windows selbst Spiele, um Mitteilungen zurückzuhalten,
2. das Programm in der Spieleliste der Xbox Game Bar steht (HKCU\\System\\GameConfigStore\\Children, Wert
   MatchedExeFullPath) - dort trägt Windows erkannte Spiele ein, auch solche im Fenster,
3. das Programm in einer bekannten Spielebibliothek liegt (Steam, Epic, Xbox-App, GOG, Riot, Ubisoft, EA),
4. Minecraft Java läuft: Programm javaw/java mit einem Fenstertitel, der mit "Minecraft" beginnt.
   Ein Launcher davor zählt wie am Mac mit, sofern er selbst als Spiel gilt.

Energie: Das Urteil je Prozess wird zwischengespeichert, die Game-Bar-Liste höchstens alle paar Minuten neu
gelesen. Die Vollbildabfrage ist ein einzelner Aufruf ohne Wartezeit.
"""
from __future__ import annotations

import logging
import re
import sys
import time

log = logging.getLogger(__name__)

QUNS_RUNNING_D3D_FULL_SCREEN = 3
LIBRARY_MARKERS = (
    "\\steamapps\\common\\", "\\epic games\\", "\\xboxgames\\", "\\gog galaxy\\games\\", "\\gog games\\",
    "\\riot games\\", "\\ubisoft game launcher\\games\\", "\\ea games\\",
)
GAME_CONFIG_STORE = r"System\GameConfigStore\Children"
STORE_MAX_AGE_S = 300.0
MAX_LAUNCHER_DEPTH = 3
CACHE_MAX = 256
_JAVA_PROCESS = re.compile(r"^javaw?(\.exe)?$", re.IGNORECASE)
_MINECRAFT_TITLE = re.compile(r"^Minecraft\b", re.IGNORECASE)

_verdicts: dict[tuple[int, str | None], bool] = {}
_store: tuple[float, frozenset[str]] = (0.0, frozenset())


def _norm(path: str | None) -> str:
    return (path or "").replace("/", "\\").lower()


def in_game_library(path: str | None) -> bool:
    p = _norm(path)
    return bool(p) and any(marker in p for marker in LIBRARY_MARKERS)


def d3d_fullscreen() -> bool:
    """Meldet Windows gerade ein Direct3D-Vollbild (exklusives Spiel)?"""
    if sys.platform != "win32":
        return False
    import ctypes

    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
    except (OSError, AttributeError):
        return False
    return state.value == QUNS_RUNNING_D3D_FULL_SCREEN


def _read_game_store() -> frozenset[str]:
    """Pfade der Programme, die die Xbox Game Bar als Spiel kennt (klein geschrieben)."""
    if sys.platform != "win32":
        return frozenset()
    import winreg

    paths: set[str] = set()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAME_CONFIG_STORE) as root:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(root, name) as child:
                        value, _ = winreg.QueryValueEx(child, "MatchedExeFullPath")
                    if isinstance(value, str) and value:
                        paths.add(_norm(value))
                except OSError:
                    continue
    except OSError:
        pass
    return frozenset(paths)


def known_games() -> frozenset[str]:
    global _store
    stamp, paths = _store
    now = time.monotonic()
    if not stamp or now - stamp > STORE_MAX_AGE_S:
        paths = _read_game_store()
        _store = (now, paths)
    return paths


def _is_game_path(path: str | None) -> bool:
    if not path:
        return False
    return in_game_library(path) or _norm(path) in known_games()


def _parent(pid: int) -> tuple[int, str | None] | None:
    try:
        import psutil

        parent = psutil.Process(pid).parent()
        if parent is None or parent.pid <= 4:
            return None
        return parent.pid, parent.exe() or None
    except Exception:
        return None


def _decide(pid: int, path: str | None) -> bool:
    if _is_game_path(path):
        return True
    current = pid
    for _ in range(MAX_LAUNCHER_DEPTH):
        parent = _parent(current)
        if parent is None:
            return False
        current, parent_path = parent
        if _is_game_path(parent_path):
            return True
    return False


def is_game(window) -> bool:
    """Ist `window` (winutil.WindowInfo des vordersten Fensters, oder None) ein Spiel?"""
    if window is None:
        return False
    if _JAVA_PROCESS.match(window.process_name or "") and _MINECRAFT_TITLE.match(window.title or ""):
        return True
    if d3d_fullscreen():
        return True
    if not window.pid:
        return False
    key = (int(window.pid), window.exe_path)
    verdict = _verdicts.get(key)
    if verdict is None:
        try:
            verdict = _decide(int(window.pid), window.exe_path)
        except Exception:
            log.debug("Spielerkennung für %s fehlgeschlagen", window.process_name, exc_info=True)
            verdict = False
        if len(_verdicts) >= CACHE_MAX:
            _verdicts.clear()
        _verdicts[key] = verdict
    return verdict
