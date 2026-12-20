"""Verbindung zur nativen Windows-Oberfläche (zeitspur/winnative.py): Protokoll und Freigabe der Bridge-Methoden.

Die Tests laufen auf jeder Plattform: Statt ZeitspurUI.exe hängt ein Python-Kindprozess an den Pipes, der
Aufträge schreibt und die Antworten zurückmeldet.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import types

import pytest

from zeitspur import winnative


class FakeBridge:
    def __init__(self):
        self.calls = []

    def get_day(self, day):
        self.calls.append(("get_day", day))
        return {"date": day, "lanes": []}

    def kaputt(self):
        raise RuntimeError("Datenbank weg")

    def _privat(self):
        return "geheim"


def _app():
    return types.SimpleNamespace(bridge=FakeBridge(), _visible=False)


def test_dispatch_ruft_bridge_methode_mit_argumenten():
    app = _app()
    assert winnative.dispatch(app, {"id": 3, "method": "get_day", "args": ["2026-01-05"]}) == {
        "id": 3, "result": {"date": "2026-01-05", "lanes": []}}
    assert app.bridge.calls == [("get_day", "2026-01-05")]


@pytest.mark.parametrize("method", ["_privat", "__init__", "gibts_nicht", None, 42])
def test_dispatch_lehnt_private_und_unbekannte_methoden_ab(method):
    answer = winnative.dispatch(_app(), {"id": 1, "method": method, "args": []})
    assert answer["id"] == 1 and "result" not in answer
    assert "Unbekannte Funktion" in answer["error"]


def test_dispatch_meldet_fehler_als_text():
    answer = winnative.dispatch(_app(), {"id": 2, "method": "kaputt"})
    assert answer == {"id": 2, "error": "Datenbank weg"}


def test_dispatch_verlangt_argumentliste():
    answer = winnative.dispatch(_app(), {"id": 4, "method": "get_day", "args": {"day": "x"}})
    assert "Liste" in answer["error"]


def test_ui_event_setzt_sichtbarkeit():
    app = _app()
    winnative.dispatch(app, {"id": 5, "method": "ui_event", "args": ["shown"]})
    assert app._visible is True
    winnative.dispatch(app, {"id": 6, "method": "ui_event", "args": ["hidden"]})
    assert app._visible is False


def test_enabled_ohne_schalter_und_mit_web_rueckfall(monkeypatch, tmp_path):
    exe = tmp_path / "ZeitspurUI.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(winnative, "exe_path", lambda: exe)
    monkeypatch.setattr(winnative.sys, "platform", "win32")
    monkeypatch.delenv(winnative.ENV_WEB_UI, raising=False)
    assert winnative.enabled() is True             # Windows 1.0: native Oberfläche, sobald sie da ist
    monkeypatch.setenv(winnative.ENV_WEB_UI, "1")
    assert winnative.enabled() is False            # Rückfall auf die Webseite
    monkeypatch.delenv(winnative.ENV_WEB_UI)
    monkeypatch.setattr(winnative, "exe_path", lambda: None)
    assert winnative.enabled() is False            # ohne gebaute Oberfläche die Webseite
    monkeypatch.setattr(winnative, "exe_path", lambda: exe)
    monkeypatch.setattr(winnative.sys, "platform", "darwin")
    assert winnative.enabled() is False


# Kindprozess, der sich wie die Oberfläche verhält: zwei Aufträge, eine unlesbare Zeile, dann auf Antworten warten
CHILD = r"""
import json, sys
out = sys.stdout.buffer
out.write(b'{"id": 1, "method": "get_day", "args": ["2026-01-05"]}\n')
out.write(b'kein json\n')
out.write(b'{"id": 2, "method": "_privat", "args": []}\n')
out.flush()
seen = []
for line in sys.stdin.buffer:
    msg = json.loads(line)
    seen.append(msg)
    if len([m for m in seen if "id" in m]) == 2:
        break
for line in sys.stdin.buffer:      # auf das Ende warten (quit + geschlossenes stdin)
    seen.append(json.loads(line))
sys.stderr.write(json.dumps(seen))
"""


def test_ui_prozess_beantwortet_auftraege_ueber_pipes(tmp_path):
    app = _app()
    done = threading.Event()
    captured = {}

    def popen(cmd, **kwargs):
        kwargs["stderr"] = subprocess.PIPE
        proc = subprocess.Popen([sys.executable, "-c", CHILD], **kwargs)
        captured["proc"] = proc
        return proc

    ui = winnative.UiProcess(app, tmp_path / "ZeitspurUI.exe", popen=popen)
    proc = captured["proc"]

    def wait_for_answers():
        # Die Oberfläche hat beide Antworten, sobald sie auf das Ende wartet - dann sauber schließen.
        import time
        for _ in range(100):
            if app.bridge.calls:
                break
            time.sleep(0.05)
        time.sleep(0.3)
        ui.close()
        done.set()

    threading.Thread(target=wait_for_answers, daemon=True).start()
    assert done.wait(15)
    seen = json.loads(proc.stderr.read().decode("utf-8"))
    answers = {m["id"]: m for m in seen if "id" in m}
    assert answers[1] == {"id": 1, "result": {"date": "2026-01-05", "lanes": []}}
    assert "Unbekannte Funktion" in answers[2]["error"]
    assert {"event": "quit"} in seen
    assert proc.returncode == 0


@pytest.mark.parametrize("opener, event", [("show_settings", ["show", "settings"]), ("show_plugins", ["show", "plugins"]),
                                           ("show_setup", ["setup"])])
def test_fenster_oeffnen_startet_oberflaeche_und_schickt_ereignis(monkeypatch, tmp_path, opener, event):
    sent = []

    class FakeUi:
        def __init__(self, app, exe):
            self.app = app

        def alive(self):
            return True

        def event(self, name):
            sent.append(name)
            return True

    monkeypatch.setattr(winnative, "_ui", None)
    monkeypatch.setattr(winnative, "exe_path", lambda: tmp_path / "ZeitspurUI.exe")
    monkeypatch.setattr(winnative, "UiProcess", FakeUi)
    app = _app()
    assert getattr(winnative, opener)(app) is True
    assert sent == event
    assert app._visible is (event[0] == "show")
    monkeypatch.setattr(winnative, "_ui", None)
