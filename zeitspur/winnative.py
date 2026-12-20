"""Native Windows-Oberfläche (WinUI 3, Quelltext in windows/ZeitspurUI) als Kindprozess von Zeitspur.

Zeitspur startet ZeitspurUI.exe und spricht mit ihr über deren stdin/stdout - anonyme Pipes, die nur dieser eine
Kindprozess erbt. Es gibt keinen benannten Kanal und keinen Port, über den ein anderes Programm an die Daten käme.

Protokoll: eine JSON-Nachricht je Zeile (UTF-8).
    Oberfläche -> Zeitspur:  {"id": 7, "method": "get_day", "args": ["2026-12-20"]}
    Zeitspur -> Oberfläche:  {"id": 7, "result": ...}   oder   {"id": 7, "error": "..."}
    Zeitspur -> Oberfläche:  {"event": "show" | "hide" | "setup" | "settings" | "plugins" | "state_changed" | "quit"}
Erlaubt sind dieselben öffentlichen Bridge-Methoden, die pywebview der Webseite gibt (timeline_ui/bridge.py),
dazu "ui_event" für Rückmeldungen des Fensters (shown, hidden).

Ist ZeitspurUI.exe vorhanden, nutzt Zeitspur unter Windows diese Oberfläche und braucht kein WebView2 mehr;
ZEITSPUR_WEB_UI=1 erzwingt die Webseite (Rückfall, Fehlersuche).
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .app import App

log = logging.getLogger(__name__)

EXE_NAME = "ZeitspurUI.exe"
ENV_WEB_UI = "ZEITSPUR_WEB_UI"     # wie am Mac: 1 = Webseite statt nativer Oberfläche
UI_EVENT = "ui_event"
MAX_LINE = 1 << 20          # längere Zeilen von der Oberfläche gelten als Fehler, nicht als Auftrag

_ui: "UiProcess | None" = None
_lock = threading.Lock()


def exe_path() -> Path | None:
    """Im gebauten Programm neben Zeitspur.exe (Ordner ui), aus dem Quelltext der dotnet-Bauordner."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "ui" / EXE_NAME)
    root = Path(__file__).resolve().parents[1] / "windows" / "ZeitspurUI" / "bin"
    if root.is_dir():
        candidates += sorted(root.glob(f"*/Release/*/*/{EXE_NAME}"))
    return next((p for p in candidates if p.is_file()), None)


def enabled() -> bool:
    """Windows 1.0: die native Oberfläche, sobald ZeitspurUI.exe da ist. ZEITSPUR_WEB_UI=1 erzwingt die Webseite."""
    return sys.platform == "win32" and os.environ.get(ENV_WEB_UI) != "1" and exe_path() is not None


def bridge_methods(bridge: Any) -> set[str]:
    """Was die Oberfläche aufrufen darf: dieselben öffentlichen Methoden, die pywebview der Webseite gibt."""
    return {name for name in dir(type(bridge)) if not name.startswith("_") and callable(getattr(bridge, name))}


def dispatch(app: "App", message: dict[str, Any]) -> dict[str, Any]:
    """Ein Auftrag der Oberfläche -> Antwort mit derselben id. Fehler gehen als Text zurück, der Stack ins Protokoll."""
    call_id = message.get("id")
    method = message.get("method")
    try:
        args = message.get("args") or []
        if not isinstance(args, list):
            raise ValueError("Argumente müssen eine Liste sein")
        if method == UI_EVENT:
            result: Any = _ui_event(app, *args)
        elif isinstance(method, str) and method in bridge_methods(app.bridge):
            result = getattr(app.bridge, method)(*args)
        else:
            raise ValueError(f"Unbekannte Funktion: {method}")
        return {"id": call_id, "result": result}
    except Exception as e:
        log.debug("Oberfläche: %s fehlgeschlagen", method, exc_info=True)
        return {"id": call_id, "error": str(e) or type(e).__name__}


def _ui_event(app: "App", event: str) -> bool:
    if event == "shown":
        app._visible = True
    elif event == "hidden":
        app._visible = False   # nur versteckt - die Aufnahme läuft weiter
    return True


class UiProcess:
    """Der laufende Kindprozess mit Lese-Thread. Aufträge laufen in einem kleinen Pool, damit ein langsamer
    get_day die Statusabfragen nicht aufhält; geschrieben wird immer nur unter einer Sperre, zeilenweise."""

    def __init__(self, app: "App", exe: Path, popen=subprocess.Popen):
        self.app = app
        self._write_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="zeitspur-ui")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          cwd=str(exe.parent), creationflags=flags)
        self._reader = threading.Thread(target=self._read_loop, name="zeitspur-ui-lesen", daemon=True)
        self._reader.start()

    def alive(self) -> bool:
        return self.proc.poll() is None

    def send(self, message: dict[str, Any]) -> bool:
        data = (json.dumps(message, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        with self._write_lock:
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
                return True
            except (OSError, ValueError):
                log.debug("Oberfläche nicht erreichbar", exc_info=True)
                return False

    def event(self, name: str) -> bool:
        return self.send({"event": name})

    def _handle(self, message: dict[str, Any]) -> None:
        self.send(dispatch(self.app, message))

    def _read_loop(self) -> None:
        stream = self.proc.stdout
        while True:
            line = stream.readline(MAX_LINE + 1)
            if not line:
                break
            if len(line) > MAX_LINE:
                log.warning("Oberfläche: zu lange Nachricht verworfen")
                break
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                log.warning("Oberfläche: unlesbare Nachricht verworfen")
                continue
            if isinstance(message, dict) and "method" in message:
                self._pool.submit(self._handle, message)
        log.info("Native Oberfläche beendet (Rückgabewert %s)", self.proc.poll())
        self.app._visible = False

    def close(self) -> None:
        self.event("quit")
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self._pool.shutdown(wait=False, cancel_futures=True)


def _running(app: "App") -> "UiProcess | None":
    """Der laufende Oberflächen-Prozess; startet ihn beim ersten Mal (und neu, falls er beendet wurde)."""
    global _ui
    with _lock:
        if _ui is None or not _ui.alive():
            exe = exe_path()
            if exe is None:
                return None
            log.info("Native Oberfläche startet: %s", exe)
            _ui = UiProcess(app, exe)
        return _ui


def show(app: "App") -> bool:
    """Zeitstrahl-Fenster zeigen."""
    ui = _running(app)
    if ui is None:
        return False
    app._visible = True
    return ui.event("show")


def show_setup(app: "App") -> bool:
    """Ersteinrichtung zeigen (Assistent); nach dem Abschluss öffnet die Oberfläche selbst den Zeitstrahl."""
    ui = _running(app)
    return ui is not None and ui.event("setup")


def show_settings(app: "App") -> bool:
    """Einstellungsfenster der nativen Oberfläche öffnen (startet den Prozess bei Bedarf)."""
    if not show(app):
        return False
    return _ui is not None and _ui.event("settings")


def show_plugins(app: "App") -> bool:
    """Plugin-Fenster der nativen Oberfläche öffnen (startet den Prozess bei Bedarf)."""
    if not show(app):
        return False
    return _ui is not None and _ui.event("plugins")


def hide() -> None:
    if _ui is not None and _ui.alive():
        _ui.event("hide")


def state_changed() -> None:
    if _ui is not None and _ui.alive():
        _ui.event("state_changed")


def shutdown() -> None:
    global _ui
    with _lock:
        ui, _ui = _ui, None
    if ui is not None:
        ui.close()
