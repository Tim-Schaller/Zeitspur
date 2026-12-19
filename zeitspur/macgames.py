"""Spiele am Mac erkennen: Ist ein Spiel die vorderste App, pausiert die Aufnahme (Einstellung pause_while_gaming).

Im Spiel ändert sich das Bild in jedem Takt. Zeitspur würde alle paar Sekunden ein Vollbild aufnehmen, speichern
und die Texterkennung darüber laufen lassen: Rechenzeit, Speicherplatz und womöglich ein kurzer Ruckler im Spiel,
für Bilder, die später niemand sucht. Pausiert wird nur, solange das Spiel vorn ist; wer daneben arbeitet, wird
wie immer aufgenommen.

Als Spiel gilt ein Programm,
1. dessen App-Paket sich selbst als Spiel einordnet (LSApplicationCategoryType "public.app-category.games" oder eine
   Unterkategorie wie "public.app-category.action-games") - dieselbe Angabe, an der auch macOS Spiele erkennt,
2. das aus einer Steam-Bibliothek kommt (".../steamapps/common/..."),
3. das kein eigenes App-Paket hat, aber von einem Spiel gestartet wurde. So erbt etwa Minecraft Java, das als
   "java" läuft, die Einordnung seines Launchers (Modrinth, Prism ...).
4. Minecraft Java selbst, auch wenn der Launcher sich nach dem Start schließt: Programm "java" mit einem
   Fenstertitel, der mit "Minecraft" beginnt.

Energie: Das Urteil je Prozess wird zwischengespeichert. Je Takt kostet die Prüfung dann nur einen Wörterbuchzugriff
und einen kurzen Textvergleich; Info.plist und Prozessbaum werden nur beim ersten Blick auf einen Prozess gelesen.
"""
from __future__ import annotations

import logging
import plistlib
import re
from pathlib import Path

log = logging.getLogger(__name__)

GAME_CATEGORY = "public.app-category.games"
CATEGORY_PREFIX = "public.app-category."
STEAM_LIBRARY = "/steamapps/common/"
MAX_LAUNCHER_DEPTH = 3          # so viele Eltern-Prozesse weit wird nach einem startenden Spiel gesucht
CACHE_MAX = 256
_JAVA_PROCESS = re.compile(r"^java", re.IGNORECASE)
_MINECRAFT_TITLE = re.compile(r"^Minecraft\b", re.IGNORECASE)

_verdicts: dict[tuple[int, str | None], bool] = {}
_categories: dict[str, str | None] = {}


def _remember(cache: dict, key, value) -> None:
    if len(cache) >= CACHE_MAX:
        cache.clear()
    cache[key] = value


def is_game_category(category: str | None) -> bool:
    c = (category or "").strip().lower()
    return c == GAME_CATEGORY or (c.startswith(CATEGORY_PREFIX) and c.endswith("-games"))


def app_bundle(path: str | None) -> Path | None:
    """Das innerste .app-Paket, das `path` ist oder in dem `path` liegt (Hilfsprogramme liegen in ihrer App)."""
    if not path:
        return None
    p = Path(path)
    for candidate in (p, *p.parents):
        if candidate.suffix.lower() == ".app":
            return candidate
    return None


def app_category(path: str | None) -> str | None:
    """LSApplicationCategoryType des App-Pakets zu `path`, sonst None."""
    bundle = app_bundle(path)
    if bundle is None:
        return None
    key = str(bundle)
    if key not in _categories:
        category = None
        try:
            with open(bundle / "Contents" / "Info.plist", "rb") as f:
                value = plistlib.load(f).get("LSApplicationCategoryType")
            category = value if isinstance(value, str) else None
        except Exception:       # fehlt, unlesbar oder kein Wörterbuch: dann eben keine Einordnung
            pass
        _remember(_categories, key, category)
    return _categories[key]


def _is_game_path(path: str | None) -> bool:
    if not path:
        return False
    if STEAM_LIBRARY in path.replace("\\", "/").lower():
        return True
    return is_game_category(app_category(path))


def _parent_pid(pid: int) -> int | None:
    try:
        import psutil

        ppid = psutil.Process(pid).ppid()
    except Exception:
        return None
    return ppid if ppid > 1 else None       # 1 = launchd: kein Launcher mehr darüber


def _process_path(pid: int) -> str | None:
    try:
        import psutil

        return psutil.Process(pid).exe() or None
    except Exception:
        return None


def _decide(pid: int, path: str | None) -> bool:
    if _is_game_path(path):
        return True
    if app_bundle(path) is not None:
        return False        # eigenes App-Paket, das sich nicht als Spiel einordnet - egal, wer es gestartet hat
    current: int | None = pid
    for _ in range(MAX_LAUNCHER_DEPTH):
        current = _parent_pid(current)
        if current is None:
            return False
        if _is_game_path(_process_path(current)):
            return True
    return False


def is_game(window) -> bool:
    """Ist `window` (winutil.WindowInfo des vordersten Fensters, oder None) ein Spiel?"""
    if window is None or not window.pid:
        return False
    if _JAVA_PROCESS.match(window.process_name or "") and _MINECRAFT_TITLE.match(window.title or ""):
        return True
    key = (int(window.pid), window.exe_path)
    verdict = _verdicts.get(key)
    if verdict is None:
        try:
            verdict = _decide(int(window.pid), window.exe_path)
        except Exception:
            log.debug("Spielerkennung für %s fehlgeschlagen", window.process_name, exc_info=True)
            verdict = False
        _remember(_verdicts, key, verdict)
    return verdict


def clear_cache() -> None:
    _verdicts.clear()
    _categories.clear()
