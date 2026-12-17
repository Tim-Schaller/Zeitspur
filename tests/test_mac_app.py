"""Programm am Mac: Menueleiste, Oeffnen, Schluesselbund-Sperre, Signale, Fensterstart."""
import sys
import threading
import uuid

import pytest

from zeitspur import winutil
from zeitspur.capture import CaptureState

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Mac-Programmteile")


def test_release_seite_oeffnet_nur_die_eigene_adresse(monkeypatch):
    """Gegenstueck zu test_updater.test_release_seite_oeffnet_nur_die_eigene_adresse (dort os.startfile)."""
    from zeitspur import updater
    from zeitspur.app import App

    opened = []
    monkeypatch.setattr(winutil, "open_external", opened.append)

    class Host:
        open_release_page = App.open_release_page

        def __init__(self, status):
            self.status = status

        def update_status(self):
            return self.status

    url = updater.release_page("0.4.0")
    assert Host({"release_url": url}).open_release_page() and opened == [url]
    assert not Host({}).open_release_page() and opened == [url]


def test_protokolle_oeffnen_im_finder(monkeypatch, data_dir):
    from zeitspur.app import App

    opened = []
    monkeypatch.setattr(winutil, "open_external", opened.append)
    App.open_logs(object())
    assert opened == [str(data_dir / "logs")]


def test_open_external_lehnt_optionen_ab():
    from zeitspur import macutil

    with pytest.raises(ValueError):
        macutil.open_external("-a Terminal")


def test_gesperrter_schluesselbund_legt_nichts_beiseite(monkeypatch, data_dir):
    """Ist der Schluesselbund gesperrt oder der Zugriff abgelehnt, sind die Daten in Ordnung: kein Neuanfang."""
    from zeitspur import app as app_mod
    from zeitspur import mackeychain
    from zeitspur.config import Config

    db = data_dir / "zeitspur.db"
    db.write_bytes(b"verschluesselt")
    (data_dir / "key.bin").write_bytes(mackeychain.BLOB_MAGIC + b"x" * 40)

    class Locked:
        def get(self, service, account):
            raise mackeychain.KeychainUnavailable("Der Zugriff auf den Schlüsselbund wurde abgelehnt")

    monkeypatch.setattr(mackeychain, "_store", Locked())
    shown = []
    monkeypatch.setattr(winutil, "message_box", lambda text, **kw: shown.append(text) or 1)
    monkeypatch.setattr(app_mod.App, "_offer_database_reset", lambda *a, **k: pytest.fail("kein Neuanfang"))
    app = app_mod.App.__new__(app_mod.App)
    app.cfg, app.autostart, app.tray = Config(), False, None
    assert app.open_storage() is False
    assert db.read_bytes() == b"verschluesselt" and (data_dir / "key.bin").exists()
    assert shown and "Schlüsselbund" in shown[0] and "unverändert" in shown[0]
    shown.clear()
    app.autostart = True                     # unbeaufsichtigt: kein Dialog
    assert app.open_storage() is False and shown == []


def test_zweite_instanz_zeigt_das_fenster_der_ersten(monkeypatch):
    """--show einer zweiten Instanz kommt ueber das Anzeige-Signal bei der laufenden an."""
    from zeitspur import app as app_mod

    name = f"Local\\Zeitspur.Test.{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(winutil, "EVENT_SHOW", name + ".Show")
    monkeypatch.setattr(winutil, "EVENT_QUIT", name + ".Quit")
    monkeypatch.setattr(app_mod, "IPC_WAIT_MS", 10_000)
    shown, quit_ = threading.Event(), threading.Event()
    host = app_mod.App.__new__(app_mod.App)
    host.stop_event = threading.Event()
    host.show_window = shown.set
    host.request_quit = lambda: (quit_.set(), host.stop_event.set())
    t = threading.Thread(target=host._ipc_loop, daemon=True)
    t.start()
    for _ in range(100):
        if winutil.signal_event(winutil.EVENT_SHOW):
            break
        threading.Event().wait(0.02)
    assert shown.wait(2)
    assert winutil.signal_event(winutil.EVENT_QUIT) and quit_.wait(2)
    t.join(2)
    assert not t.is_alive()                  # trotz 10 s Wartezeit sofort beendet


def test_menueleisten_symbol_ohne_animation():
    """Schablonen-Bilder wie die Systemsymbole: je Zustand ein Standbild, 1x und Retina - nie ein Takt, der die
    Menueleiste neu zeichnen liesse."""
    from zeitspur import macicons, macmenubar

    for glyph in macicons.GLYPHS:
        for px in (18, 36):
            img = macicons.draw_glyph(glyph, px)
            assert img.size == (px, px) and img.mode == "RGBA"
            assert {p[:3] for p in img.get_flattened_data()} == {(0, 0, 0)}       # nur Deckkraft, macOS faerbt
            assert img.getpixel((0, 0))[3] == 0 and img.getpixel((px // 2, px // 2))[3] > 0 or glyph == "paused"
        ns = macmenubar.icon_image(glyph)
        assert ns.isTemplate() and tuple(ns.size()) == (18.0, 18.0) and len(ns.representations()) == 2
    source = open(macmenubar.__file__, encoding="utf-8").read()
    assert "threading.Timer" not in source and "_animate" not in source


def test_zustaende_haben_eigene_formen():
    from zeitspur import macicons

    assert macicons.glyph_for(CaptureState.RECORDING) == "recording"
    assert macicons.glyph_for(CaptureState.PAUSED) == "paused"
    assert macicons.glyph_for(CaptureState.ERROR) == macicons.glyph_for(CaptureState.NO_DISK) == "problem"
    assert {macicons.glyph_for(s) for s in (CaptureState.LOCKED, CaptureState.IDLE, CaptureState.STARTING)} == {"rest"}
    shapes = {g: macicons.draw_glyph(g, 36).tobytes() for g in macicons.GLYPHS}
    assert len(set(shapes.values())) == len(macicons.GLYPHS)


def test_menue_hat_systemsymbole():
    from zeitspur import macmenubar

    missing = [n for n in macmenubar.SYMBOLS.values() if macmenubar.symbol(n) is None]
    assert missing == []
    assert macmenubar.symbol("circle.fill", (52, 168, 83)) is not None


def test_menueleiste_liest_die_datenbank_erst_beim_oeffnen(monkeypatch):
    from zeitspur import macmenubar

    calls = []

    class FakeApp:
        _visible = False

        def status_summary(self):
            calls.append(threading.current_thread().name)
            return {"label": "Aufnahme läuft", "state": "recording", "detail": "", "ready": True,
                    "entries_today": 12, "db_size_mb": 40.0, "pending_ocr": 0}

        def langdock_status_line(self):
            return "Langdock: aus"

    icon = macmenubar.MenuBarIcon(FakeApp())
    icon.update_state(CaptureState.RECORDING)                # ohne Symbol: nur Text, keine Datenbank
    icon.refresh_menu()
    assert calls == []
    monkeypatch.setattr(macmenubar, "_on_main", lambda fn, *a: None)
    icon._refresh_lines()
    assert calls and icon._lines["stats"] == "Heute 12 Einträge · DB 40 MB · OCR offen 0"


def test_fensterstart_mit_kennung_fuer_kartenkacheln():
    """OpenStreetMap blockt Fenster ohne eigene Kennung (403): am Mac setzt WKWebView den User-Agent."""
    import inspect

    from zeitspur import __version__, service_main

    source = inspect.getsource(service_main._run)
    assert '"user_agent": "Zeitspur/" + __version__' in source
    assert service_main.MAC_MENU_TEXTS["cocoa.menu.copy"] == "Kopieren"
    assert __version__


def test_fenster_kommt_beim_zeigen_nach_vorne(monkeypatch):
    """Seit macOS 14 entstand das Fenster sonst hinter dem aktiven Programm - die Ersteinrichtung blieb unsichtbar."""
    from zeitspur import app as app_mod
    from zeitspur import macmenubar

    calls = []
    monkeypatch.setattr(macmenubar, "bring_to_front", lambda title="Zeitspur": calls.append("vorne"))
    monkeypatch.setattr(macmenubar, "set_dock_visible", lambda visible: calls.append(("dock", visible)))
    monkeypatch.setattr(winutil, "ensure_window_on_screen", lambda title: False)

    class Window:
        def show(self):
            calls.append("show")

        def restore(self):
            calls.append("restore")

    host = app_mod.App.__new__(app_mod.App)
    host.window, host._visible = Window(), False
    host.window_loaded = threading.Event()
    host._reveal_pending = False
    host._reveal_lock = threading.Lock()
    app_mod.App.show_window(host)
    assert calls == [("dock", True), "show", "restore", "vorne"]
    calls.clear()
    host._visible = True                       # Start mit sichtbarem Fenster (Ersteinrichtung)
    app_mod.App.on_loaded(host)
    assert calls == ["vorne"]


def test_bruecke_zur_oberflaeche_ohne_eval(monkeypatch):
    """WebKit haelt die CSP der Oberflaeche streng ein (kein eval). Die gepinnte pywebview-Fassung muss sich
    anpassen lassen - sonst bliebe das Fenster leer (am Mac beobachtet: keine Ersteinrichtung)."""
    from pathlib import Path

    import webview
    import webview.util as util
    from webview.window import Window

    from zeitspur import macwebview

    api_js = (Path(webview.__file__).parent / "js" / "api.js").read_text(encoding="utf-8")
    safe = macwebview.csp_safe_js(api_js)
    assert "new Function" not in safe and "eval(" not in safe and "_jsApiCallback(name" in safe
    with pytest.raises(ValueError):
        macwebview.csp_safe_js("var x = 1;")

    monkeypatch.setattr(util, "load_js_files", util.load_js_files)
    monkeypatch.setattr(Window, "evaluate_js", Window.evaluate_js)
    monkeypatch.setattr(util, "_zeitspur_csp_safe", False, raising=False)
    assert macwebview.patch_pywebview() is True

    class FakeWindow:
        ran = []

        def run_js(self, script):
            self.ran.append(script)
            return "ok"

    fake = FakeWindow()
    assert Window.evaluate_js(fake, 'window.pywebview._returnValuesCallbacks["a"]["1"]({value: "1"})') == "ok"
    assert fake.ran and "eval" not in fake.ran[0]


def test_csp_der_oberflaeche_bleibt_streng():
    from zeitspur.timeline_ui.bridge import build_html

    html = build_html()
    csp = html.split('http-equiv="Content-Security-Policy" content="', 1)[1].split('"', 1)[0]
    assert "unsafe-eval" not in csp and "unsafe-inline" not in csp and "script-src 'nonce-" in csp


def test_beenden_durch_macos_faehrt_sauber_herunter():
    """Abmelden, Neustart, „Beenden & erneut öffnen“: Zeitspur beendet sich wirklich - statt das Fenster zu verstecken."""
    from zeitspur import macmenubar

    calls = []

    class FakeApp:
        def shutdown(self):
            calls.append("shutdown")

    delegate = macmenubar.ZeitspurAppDelegate.alloc().initWithOwner_(macmenubar.MenuBarIcon(FakeApp()))
    assert delegate.applicationShouldTerminate_(None) == macmenubar.NS_TERMINATE_NOW
    assert calls == ["shutdown"]
    assert delegate.applicationSupportsSecureRestorableState_(None)


def test_freigabe_knopf_oeffnet_die_systemeinstellungen(monkeypatch):
    from zeitspur.timeline_ui.bridge import Bridge

    opened, asked = [], []
    monkeypatch.setattr(winutil, "open_external", opened.append)
    monkeypatch.setattr(winutil, "request_screen_capture_access", lambda: asked.append(1) or False)
    bridge = Bridge.__new__(Bridge)
    assert bridge.request_screen_capture() is True
    assert asked == [1] and opened == [winutil.SCREEN_CAPTURE_SETTINGS_URL]
    assert "Privacy_ScreenCapture" in opened[0]


def test_start_fragt_macos_nach_der_freigabe(monkeypatch, storage):
    from zeitspur import app as app_mod
    from zeitspur.config import Config

    asked = []
    monkeypatch.setattr(winutil, "screen_capture_allowed", lambda: False)
    monkeypatch.setattr(winutil, "request_screen_capture_access", lambda: asked.append(1) or False)
    for cls in ("CaptureLoop", "MaintenanceJob", "EventSyncThread", "PluginObserverThread", "OcrWorker"):
        monkeypatch.setattr(app_mod, cls, lambda *a, **k: type("T", (), {"start": lambda self: None})())
    host = app_mod.App.__new__(app_mod.App)
    host.cfg, host.storage, host.stop_event, host.autostart = Config(), storage, threading.Event(), False
    host.ocr_worker = None
    monkeypatch.setattr(app_mod.App, "_apply_langdock", lambda self: None)
    monkeypatch.setattr(app_mod.App, "_on_capture_state", lambda self, s, d: None)
    monkeypatch.setattr(app_mod.App, "_on_cleanup_report", lambda self, r: None)
    app_mod.App.start_workers(host)
    assert asked == [1]
