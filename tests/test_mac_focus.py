"""Fokusfilter am Mac (macfocus): Stand lesen, merken, Pausengrund - und der Vertrag mit der Swift-Erweiterung.

Den echten Fokusstand des Testrechners liest kein Test: conftest setzt eine Attrappe für libnotify ein. Nur
test_echte_libnotify spricht libnotify direkt an, mit einem zufälligen Namen, den sonst niemand kennt."""
import ctypes
import re
import sys
import time
import uuid
from pathlib import Path

import pytest

from zeitspur import macfocus

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Fokusfilter nur am Mac")

SWIFT = Path(__file__).resolve().parents[1] / "mac" / "ZeitspurFokus" / "Sources" / "ZeitspurFokus.swift"


@pytest.mark.parametrize("state, only_in_focus, reason", [
    (macfocus.UNKNOWN, False, ""),
    (macfocus.FREE, False, ""),
    (macfocus.RECORD, False, ""),
    (macfocus.PAUSE, False, macfocus.REASON_PAUSE),
    (macfocus.UNKNOWN, True, macfocus.REASON_NOT_ALLOWED),
    (macfocus.FREE, True, macfocus.REASON_NOT_ALLOWED),
    (macfocus.RECORD, True, ""),
    (macfocus.PAUSE, True, macfocus.REASON_PAUSE),
])
def test_pausengrund(state, only_in_focus, reason):
    assert macfocus.pause_reason(state, only_in_focus) == reason


def test_stand_wird_gelesen_und_gemerkt(tmp_path, focus_notify):
    path = tmp_path / macfocus.STATE_FILE
    watcher = macfocus.FocusWatcher(path)
    assert focus_notify.names == [macfocus.NOTIFY_NAME]
    assert watcher.poll() == macfocus.UNKNOWN and not path.exists()       # noch nichts gesetzt
    focus_notify.set_state(macfocus.PAUSE)
    assert watcher.poll() == macfocus.PAUSE
    assert path.read_text(encoding="ascii").strip() == "2"
    assert watcher.poll() == macfocus.PAUSE                               # ohne neue Meldung: gemerkt
    focus_notify.set_state(macfocus.FREE)
    assert watcher.poll() == macfocus.FREE and path.read_text(encoding="ascii").strip() == "1"
    watcher.close()
    assert focus_notify.closed == 1


def test_nach_neustart_gilt_der_gemerkte_stand(tmp_path, focus_notify):
    path = tmp_path / macfocus.STATE_FILE
    path.write_text("2\n", encoding="ascii")
    watcher = macfocus.FocusWatcher(path)
    # Nach dem Neustart steht bei macOS noch nichts (0): Der gemerkte Stand bleibt, bis die Erweiterung meldet
    assert watcher.poll() == macfocus.PAUSE
    focus_notify.set_state(macfocus.RECORD)
    assert watcher.poll() == macfocus.RECORD


@pytest.mark.parametrize("content", ["", "kaputt", "7", "-1"])
def test_unbrauchbare_datei_heisst_unbekannt(tmp_path, content):
    path = tmp_path / macfocus.STATE_FILE
    path.write_text(content, encoding="ascii")
    assert macfocus.FocusWatcher(path).poll() == macfocus.UNKNOWN


def test_fremde_werte_werden_ignoriert(tmp_path, focus_notify):
    watcher = macfocus.FocusWatcher(tmp_path / macfocus.STATE_FILE)
    focus_notify.set_state(macfocus.PAUSE)
    watcher.poll()
    focus_notify.set_state(99)
    assert watcher.poll() == macfocus.PAUSE


def test_ohne_abo_bleibt_der_gemerkte_stand(tmp_path, monkeypatch):
    class Kaputt:
        def register(self, name):
            return None

    monkeypatch.setattr(macfocus, "_open", lambda: Kaputt())
    path = tmp_path / macfocus.STATE_FILE
    path.write_text("2", encoding="ascii")
    watcher = macfocus.FocusWatcher(path)
    assert watcher.poll() == macfocus.PAUSE
    watcher.close()


def test_echte_libnotify():
    """Die ctypes-Signaturen gegen die echte libnotify: Ein Abo hält den Zustand, den ein anderer setzt."""
    name = f"io.github.tim-schaller.Zeitspur.test.{uuid.uuid4().hex}"
    lib = macfocus._LibNotify()
    token = lib.register(name)
    assert token is not None
    try:
        assert lib.changed(token)               # die erste Prüfung meldet immer eine Änderung
        assert lib.state(token) == 0
        assert not lib.changed(token)
        # so wie die Swift-Erweiterung: eigenes Abo, Zustand setzen, melden, Abo beenden
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        other = ctypes.c_int(0)
        assert libc.notify_register_check(name.encode(), ctypes.byref(other)) == 0
        assert libc.notify_set_state(other, ctypes.c_uint64(macfocus.PAUSE)) == 0
        assert libc.notify_post(name.encode()) == 0
        libc.notify_cancel(other)
        assert lib.state(token) == macfocus.PAUSE     # der Zustand liegt sofort an ...
        deadline = time.monotonic() + 2
        while not lib.changed(token):                 # ... die Änderungsmeldung nach einigen Millisekunden
            assert time.monotonic() < deadline, "keine Änderungsmeldung"
            time.sleep(0.01)
    finally:
        lib.close(token)


def test_vertrag_mit_der_swift_erweiterung():
    """Name und Zahlen müssen in Python und Swift gleich sein, sonst kommt nichts oder das Falsche an."""
    src = SWIFT.read_text(encoding="utf-8")
    assert f'let fokusMeldung = "{macfocus.NOTIFY_NAME}"' in src
    values = dict(re.findall(r"case (\w+) = (\d+)", src))
    assert values == {"frei": str(macfocus.FREE), "pausieren": str(macfocus.PAUSE), "aufnehmen": str(macfocus.RECORD)}
    # Die Rohwerte der Auswahl speichert macOS mit jedem Filter: Sie dürfen sich nie ändern
    assert re.search(r"enum Aufnahme: String, AppEnum \{.*?case pausieren\s+case aufnehmen", src, re.S)
