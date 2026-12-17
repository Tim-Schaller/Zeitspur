"""Abgeschottete Zeitspur-Instanz für Entwicklung und Energiemessungen am Mac.

Startet Zeitspur aus dem Quelltext mit eigenem Home, eigenem Datenordner, Schlüssel nur im Arbeitsspeicher und
eigenen Sperr-/Ereignisnamen: Sie läuft neben dem installierten Zeitspur, ohne dessen Daten, Schlüsselbund oder
Autostart anzufassen. Der Datenordner wird bei jedem Start geleert (der Schlüssel lebt nur im Arbeitsspeicher).

    .venv/bin/python tools/mac_testinstanz.py [--show] [--ordner PFAD]

Umgebung (optional):
    FAKE_BATTERY=1          Akkubetrieb vortäuschen (Aufnahme seltener, Texterkennung pausiert)
    OFF=capture,ocr,events,cleanup,menubar,patch   Teile abschalten (Messungen)
    ZEITSPUR_WEB_UI=1       Webseite statt nativer Oberfläche
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _prepare(folder: Path, first_run: bool = False) -> None:
    data, home = folder / "daten", folder / "home"
    data.mkdir(parents=True, exist_ok=True)
    home.mkdir(parents=True, exist_ok=True)
    for f in glob.glob(str(data / "zeitspur.db*")) + glob.glob(str(data / "key.bin")):
        os.remove(f)
    cfg = data / "config.yaml"
    if first_run:
        cfg.unlink(missing_ok=True)   # ohne Konfiguration beginnt die Ersteinrichtung
    elif not cfg.exists():   # sonst käme die Ersteinrichtung
        cfg.write_text(f"db_path: {data / 'zeitspur.db'}\n", encoding="utf-8")
    os.environ["HOME"] = str(home)
    os.environ["ZEITSPUR_DATA_DIR"] = str(data)


def _patch() -> None:
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))
    from conftest import MemoryKeychain

    from zeitspur import macbrowsers, mackeychain, macutil, winutil

    mackeychain._store = MemoryKeychain()
    original = macutil._runtime_path
    macutil._runtime_path = lambda name, suffix: original("ZeitspurTestinstanz." + name.rsplit("\\", 1)[-1], suffix)
    macbrowsers._osascript = lambda script: (False, "in der Testinstanz gesperrt")   # keine Automation-Rückfrage
    macutil.message_box = winutil.message_box = lambda *a, **k: 7                     # nie ein Dialog: "Nein"
    if os.environ.get("FAKE_BATTERY") == "1":
        macutil.on_battery = winutil.on_battery = lambda: True
    off = set(filter(None, os.environ.get("OFF", "").split(",")))

    def idle(self):
        self.stop_event.wait() if hasattr(self, "stop_event") else time.sleep(10 ** 6)

    def off_threads(module):
        for name in dir(module):
            obj = getattr(module, name)
            if isinstance(obj, type) and issubclass(obj, threading.Thread) and obj.__module__ == module.__name__:
                obj.run = idle

    if "capture" in off:
        from zeitspur.capture import CaptureLoop
        CaptureLoop.run = idle
    if "ocr" in off:
        from zeitspur.ocr_worker import OcrWorker
        OcrWorker.run = idle
    if "events" in off:
        from zeitspur import events_sync
        off_threads(events_sync)
    if "cleanup" in off:
        from zeitspur import cleanup
        off_threads(cleanup)
    if "menubar" in off:
        from zeitspur import macmenubar
        macmenubar.MenuBarIcon.run = lambda self: self._stopped.wait()
        macmenubar.MenuBarIcon.update_state = lambda self, *a, **k: None
        macmenubar.MenuBarIcon.refresh_menu = lambda self: None
    if "patch" in off:
        from zeitspur import macwebview
        macwebview.patch_pywebview = lambda: None


def _seed_demo_events(app, days: int) -> None:
    """Erfundene Termine, Gespräche, Mails und Ortsdaten (tools/demo_ui.py) für die Ereignis- und Orte-Spuren."""
    from datetime import date, timedelta

    from tools.demo_ui import KNOWN_PLACES, _ms, demo_events

    app.cfg.known_places = list(KNOWN_PLACES)     # nur im Arbeitsspeicher: "Büro", "Zuhause"
    app.cfg.map_enabled = True                    # erfundene Orte - die Karte darf sie zeigen
    for offset in range(days):
        day = date.today() - timedelta(days=offset)
        for source, rows in demo_events(day).items():
            app.storage.replace_events(source, _ms(day, 0, 0), _ms(day + timedelta(days=1), 0, 0), rows)


def _seed_dense(storage) -> None:
    """Ein dichter Arbeitstag wie in echt: drei Monitore, viele kurze Fensterwechsel (20 s bis 6 min), Pausen.
    Ein Bild je Programm und Titel (gerendert wird nur einmal) - sonst dauerte das Anlegen Minuten."""
    import random
    from datetime import date, datetime, timedelta

    from tools.seed_demo_db import APPS, render_fake_screenshot
    from zeitspur import timeutil

    rnd = random.Random(99)
    images: dict = {}
    day = date.today()
    for monitor in (1, 2, 3):
        t = datetime(day.year, day.month, day.day, 8, rnd.randint(0, 30))
        end = datetime(day.year, day.month, day.day, 17, 30)
        while t < end:
            if rnd.random() < 0.04:                        # Pause
                t += timedelta(minutes=rnd.randint(10, 60))
                continue
            app, titles, lines = rnd.choice(APPS[:monitor + 3])
            title = rnd.choice(titles)
            key = (app, title)
            if key not in images:
                images[key] = render_fake_screenshot(app, title, lines[:3])
            webp, text = images[key]
            dur = timedelta(seconds=rnd.choice([20, 30, 45, 60, 90, 120, 240, 360]))
            eid = storage.insert_entry(ts_start=timeutil.to_ms(t), ts_end=timeutil.to_ms(t + dur), monitor_id=monitor,
                                       process_name=app, window_title=title, exe_path=None, width=1280, height=800,
                                       webp=webp)
            storage.set_ocr_result(eid, text, 90.0)
            t += dur + timedelta(seconds=rnd.choice([0, 0, 5, 10]))


def _seed_demo(days: int, dense: bool = False) -> None:
    """Erfundene Einträge (tools/seed_demo_db.py) gleich nach dem Öffnen der Datenbank - statt echter Aufnahmen."""
    import random

    from tools.seed_demo_db import seed
    from zeitspur.app import App
    from zeitspur.capture import CaptureLoop

    original = App.open_storage

    def open_storage(self):
        ok = original(self)
        if ok:
            random.seed(4711)
            if dense:
                _seed_dense(self.storage)
            else:
                seed(self.storage, days)
            if not os.environ.get("OHNE_EREIGNISSE"):
                _seed_demo_events(self, days)
        return ok

    App.open_storage = open_storage
    CaptureLoop.run = lambda self: self.stop_event.wait()   # Demo: nichts Echtes dazu aufnehmen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ordner", type=Path, default=Path(tempfile.gettempdir()) / "zeitspur-testinstanz")
    parser.add_argument("--demo", type=int, metavar="TAGE", default=0,
                        help="erfundene Einträge für so viele Tage (bis heute) statt echter Aufnahmen")
    parser.add_argument("--dicht", action="store_true", help="mit --demo: ein dichter Tag auf drei Monitoren")
    parser.add_argument("--oeffnen", choices=["einstellungen", "plugins"], help="nach dem Start zusätzlich dieses Fenster öffnen")
    parser.add_argument("--ersteinrichtung", action="store_true", help="ohne Konfiguration starten (Assistent)")
    args, rest = parser.parse_known_args()
    _prepare(args.ordner, first_run=args.ersteinrichtung)
    _patch()
    if args.demo:
        sys.path.insert(0, str(ROOT))
        _seed_demo(args.demo, dense=args.dicht)
    if args.oeffnen:
        def open_later():
            time.sleep(25)
            from zeitspur import macnative
            (macnative.show_settings if args.oeffnen == "einstellungen" else macnative.show_plugins)()
        threading.Thread(target=open_later, daemon=True).start()
    from zeitspur import service_main

    return service_main.main(rest)


if __name__ == "__main__":
    sys.exit(main())
