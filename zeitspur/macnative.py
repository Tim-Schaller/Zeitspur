"""Native Mac-Oberfläche (SwiftUI mit Liquid Glass, Quelltext in mac/ZeitspurUI) im Zeitspur-Prozess.

Zeitspur lädt die Swift-Bibliothek in den eigenen Prozess: Freigaben, Schlüsselbund und Menüleiste bleiben, wie
sie sind, und die Oberfläche spricht über dieselben Methoden mit Python wie bisher die Webseite
(timeline_ui/bridge.py). Swift ruft `callJSON:args:` aus einem Hintergrund-Thread auf; die Antwort ist ein
JSON-Umschlag `{"result": ...}` oder `{"error": "..."}`.

Nur am Mac. Fehlt die Bibliothek (Quelltext ohne Swift-Build), bleibt es bei der Webseite.
"""
from __future__ import annotations

import ctypes
import json
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .app import App

log = logging.getLogger(__name__)

LIB_NAME = "libZeitspurUI.dylib"
# Rückmeldungen der Oberfläche, die nicht an die Bridge gehen
UI_EVENT = "ui_event"

_controller = None
_backend = None


def library_path() -> Path | None:
    """Im App-Paket unter Contents/Frameworks, aus dem Quelltext der Swift-Bauordner."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        candidates.append(exe.parent.parent / "Frameworks" / LIB_NAME)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / LIB_NAME)
    root = Path(__file__).resolve().parents[1]
    candidates.append(root / "mac" / "ZeitspurUI" / ".build" / "release" / LIB_NAME)
    return next((p for p in candidates if p.is_file()), None)


def available() -> bool:
    return sys.platform == "darwin" and library_path() is not None


def _bridge_methods(bridge) -> set[str]:
    """Was die Oberfläche aufrufen darf: dieselben öffentlichen Methoden, die pywebview der Webseite gibt."""
    return {name for name in dir(type(bridge)) if not name.startswith("_") and callable(getattr(bridge, name))}


def dispatch(app: "App", method: str, args_json: str) -> str:
    """Ein Aufruf der Oberfläche: Bridge-Methode mit Argumenten aus JSON, Antwort als JSON-Umschlag.
    Fehlermeldungen gehen wie bei der Webseite als Text zurück; der Stack bleibt im Protokoll."""
    try:
        args = json.loads(args_json or "[]")
        if not isinstance(args, list):
            raise ValueError("Argumente müssen eine Liste sein")
        if method == UI_EVENT:
            result: Any = _ui_event(app, *args)
        elif method in _bridge_methods(app.bridge):
            result = getattr(app.bridge, method)(*args)
        else:
            raise ValueError(f"Unbekannte Funktion: {method}")
        return json.dumps({"result": result}, ensure_ascii=False, default=str)
    except Exception as e:
        log.debug("Oberfläche: %s fehlgeschlagen", method, exc_info=True)
        return json.dumps({"error": str(e) or type(e).__name__}, ensure_ascii=False)


def _ui_event(app: "App", event: str) -> bool:
    """Rückmeldungen des nativen Fensters: erschienen, geschlossen (dann nur versteckt, die Aufnahme läuft
    weiter) oder "Einstellungen"/"Plugins" gewählt - die zeigt übergangsweise noch die Webseite."""
    if event == "shown":
        app._visible = True
    elif event == "hidden":
        app._visible = False
        from .macmenubar import set_dock_visible

        set_dock_visible(False)
    elif event in ("open_settings", "open_plugins"):
        app.open_web_page(event.removeprefix("open_"))
    else:
        raise ValueError(f"Unbekanntes Ereignis: {event}")
    return True


def _backend_class():
    import objc
    from Foundation import NSObject

    class ZeitspurNativeBackend(NSObject):
        """Gegenüber der Swift-Seite: nimmt `callJSON:args:` entgegen (Hintergrund-Thread)."""

        def initWithApp_(self, app):
            self = objc.super(ZeitspurNativeBackend, self).init()
            if self is None:
                return None
            self._app = app
            return self

        @objc.typedSelector(b"@@:@@")
        def callJSON_args_(self, method, args):
            return dispatch(self._app, str(method), str(args))

    return ZeitspurNativeBackend


def preload() -> bool:
    """Lädt die Bibliothek (noch ohne Verbindung zu Zeitspur). True, wenn die Oberfläche bereitsteht - dann
    braucht Zeitspur am Mac weder pywebview noch WebKit."""
    path = library_path()
    if path is None:
        return False
    try:
        import objc

        ctypes.CDLL(str(path))     # registriert die Objective-C-Klassen der Bibliothek
        objc.lookUpClass("ZSUIController")
        return True
    except Exception:
        log.exception("Native Oberfläche nicht ladbar (%s) - es bleibt bei der Webseite", path)
        return False


def load(app: "App"):
    """Verbindet die Oberfläche mit Zeitspur (im Hauptthread). None, wenn es sie nicht gibt oder sie nicht lädt."""
    global _controller, _backend
    if _controller is not None:
        return _controller
    if not preload():
        return None
    try:
        import objc

        controller = objc.lookUpClass("ZSUIController").shared()
        backend = _backend_class().alloc().initWithApp_(app)
        controller.configureWithBackend_(backend)
        if getattr(app, "window", None) is None:
            controller.installMainMenu()      # ohne pywebview: eigenes Hauptmenü (Bearbeiten, Fenster ...)
    except Exception:
        log.exception("Native Oberfläche nicht verbindbar - es bleibt bei der Webseite")
        return None
    _controller, _backend = controller, backend
    log.info("Native Oberfläche geladen: %s", library_path().name)
    return controller


def run_event_loop(bootstrap) -> None:
    """Die AppKit-Schleife ohne pywebview (blockiert den Hauptthread bis zum Beenden). bootstrap läuft wie bei
    webview.start(func=...) in einem eigenen Thread."""
    import threading

    from AppKit import NSApplication
    from PyObjCTools import AppHelper

    NSApplication.sharedApplication()
    threading.Thread(target=bootstrap, name="bootstrap", daemon=True).start()
    AppHelper.runEventLoop(installInterrupt=True)


def stop_event_loop() -> None:
    """Beendet run_event_loop (aus beliebigem Thread)."""
    from PyObjCTools import AppHelper

    AppHelper.callAfter(AppHelper.stopEventLoop)


def _on_main(fn) -> None:
    from PyObjCTools import AppHelper

    AppHelper.callAfter(fn)


def show() -> None:
    if _controller is not None:
        _on_main(_controller.showTimeline)


def show_setup() -> None:
    """Nativer Assistent der Ersteinrichtung."""
    if _controller is not None:
        _on_main(_controller.showSetup)


def show_settings() -> None:
    """Natives Einstellungsfenster (Menüleiste, ⌘,)."""
    if _controller is not None:
        _on_main(_controller.showSettings)


def show_plugins() -> None:
    """Natives Plugin-Fenster."""
    if _controller is not None:
        _on_main(_controller.showPlugins)


def hide() -> None:
    if _controller is not None:
        _on_main(_controller.hideTimeline)


def state_changed() -> None:
    """Aufnahmezustand geändert: Das Fenster lädt nur nach, wenn es zu sehen ist (entscheidet Swift)."""
    if _controller is not None:
        _on_main(_controller.stateDidChange)
