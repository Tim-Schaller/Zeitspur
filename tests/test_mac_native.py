"""Native Mac-Oberfläche (macnative): was die Swift-Seite aufrufen darf und wie das Fenster mitläuft.

Die Swift-Bibliothek selbst lädt kein Test (sie öffnete ein Fenster); geprüft wird die Python-Seite der Brücke.
"""
import json
import sys

import pytest

from tests.test_bridge import FakeApp

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="native Oberfläche nur am Mac")


@pytest.fixture
def app(storage, key):
    from zeitspur.timeline_ui.bridge import Bridge

    fake = FakeApp(storage, key)
    fake.bridge = Bridge(fake)
    fake._visible = False
    return fake


def _call(app, method, *args):
    from zeitspur import macnative

    return json.loads(macnative.dispatch(app, method, json.dumps(list(args))))


def test_oberflaeche_ruft_dieselben_methoden_wie_die_webseite(app):
    out = _call(app, "get_state")
    assert "error" not in out and out["result"]["capture_state"] == "recording"
    day = _call(app, "get_day", "2026-01-15")["result"]
    assert day["date"] == "2026-01-15" and day["lanes"] == []
    assert day["app_paths"] == {}          # nur am Mac: Programmpfade für die App-Symbole


def test_interne_und_unbekannte_methoden_sind_gesperrt(app):
    """Nur öffentliche Bridge-Methoden - wie bei pywebview, das Unterstrich-Methoden nie ans Web gibt."""
    for method in ("_close", "_invalidate_cache", "_store", "__init__", "gibt_es_nicht"):
        out = _call(app, method)
        assert "result" not in out and "Unbekannte Funktion" in out["error"]


def test_fehler_kommen_als_text_zurueck(app):
    out = _call(app, "get_day", "kein-datum")
    assert "result" not in out and out["error"]
    from zeitspur import macnative

    assert "error" in json.loads(macnative.dispatch(app, "get_state", "{}"))   # Argumente müssen eine Liste sein


def test_fensterereignisse(app, monkeypatch):
    from zeitspur import macmenubar

    dock = []
    monkeypatch.setattr(macmenubar, "set_dock_visible", dock.append)
    opened = []
    app.open_web_page = opened.append
    assert _call(app, "ui_event", "shown")["result"] is True and app._visible is True
    assert _call(app, "ui_event", "hidden")["result"] is True and app._visible is False and dock == [False]
    _call(app, "ui_event", "open_settings")
    _call(app, "ui_event", "open_plugins")
    assert opened == ["settings", "plugins"]
    assert "Unbekanntes Ereignis" in _call(app, "ui_event", "irgendwas")["error"]


def test_ohne_bibliothek_bleibt_es_bei_der_webseite(monkeypatch):
    from zeitspur import macnative

    monkeypatch.setattr(macnative, "library_path", lambda: None)
    assert macnative.available() is False
    assert macnative.load(object()) is None


def test_app_zeigt_das_native_fenster_statt_der_webseite(monkeypatch):
    from zeitspur import macmenubar, macnative
    from zeitspur.app import App

    shown, hidden = [], []
    monkeypatch.setattr(macnative, "show", lambda: shown.append(1))
    monkeypatch.setattr(macnative, "hide", lambda: hidden.append(1))
    monkeypatch.setattr(macmenubar, "set_dock_visible", lambda visible: None)
    monkeypatch.setattr(macmenubar, "bring_to_front", lambda *a: None)
    monkeypatch.setattr("zeitspur.app.winutil.ensure_window_on_screen", lambda title: None)

    class WebWindow:
        def __init__(self):
            self.calls = []

        def show(self):
            self.calls.append("show")

        def restore(self):
            self.calls.append("restore")

        def hide(self):
            self.calls.append("hide")

    class Host:
        show_window = App.show_window
        hide_window = App.hide_window

        def __init__(self):
            self.native, self.first_run, self._visible = object(), False, False
            self.window = WebWindow()

        def _run_js(self, script):
            pass

    host = Host()
    host.show_window()
    assert shown == [1] and host._visible is True and host.window.calls == []   # Webseite bleibt zu
    host.hide_window()
    assert hidden == [1] and host._visible is False
    host.show_window(web=True)                     # Einstellungen: die Webseite
    assert host.window.calls[-2:] == ["show", "restore"] and shown == [1]
    host._visible = True
    host.hide_window(web_only=True)                # Einstellungen zu - der Zeitstrahl bleibt offen
    assert hidden == [1] and host._visible is True and host.window.calls[-1] == "hide"
    setups = []
    monkeypatch.setattr(macnative, "show_setup", lambda: setups.append(1))
    host.first_run = True                          # Ersteinrichtung: der native Assistent, nicht der Zeitstrahl
    host.show_window()
    assert setups == [1] and shown == [1]
    host.native = None                             # ohne Bibliothek: wie bisher die Webseite
    host.show_window()
    assert host.window.calls[-1] == "restore" and setups == [1]


def test_ohne_bibliothek_bleibt_pywebview(monkeypatch):
    from zeitspur import macnative

    monkeypatch.setattr(macnative, "library_path", lambda: None)
    assert macnative.preload() is False


def test_beenden_ohne_webfenster_stoppt_die_eigene_schleife(monkeypatch):
    """Mac ohne pywebview: request_quit beendet die AppKit-Schleife (macnative.run_event_loop)."""
    import threading

    from zeitspur import macnative
    from zeitspur.app import App

    stopped = []
    monkeypatch.setattr(macnative, "stop_event_loop", lambda: stopped.append(1))

    class Host:
        request_quit = App.request_quit

        def __init__(self):
            self.quitting, self.window, self.native = False, None, object()
            self.stop_event = threading.Event()

    host = Host()
    host.request_quit()
    assert stopped == [1] and host.stop_event.is_set()
    host.request_quit()                       # zweites Mal: nichts mehr
    assert stopped == [1]
