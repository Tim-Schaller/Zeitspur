"""Private Browserfenster am Mac (macbrowsers): Abfrage je neuem Fenster, Zuordnung ueber die Lage, Kennzeichnung
im Titel wie unter Windows. Kein Test fragt einen echten Browser."""
import sys
import threading
import time

import pytest

from zeitspur import macbrowsers, macutil

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Mac")

EDGE = "com.microsoft.edgemac"
NORMAL = {"id": 1473, "pid": 50, "owner": "Microsoft Edge", "title": "Startseite", "layer": 0, "alpha": 1.0,
          "rect": (-2707, -1410, -987, -64)}
PRIVAT = {"id": 3713, "pid": 50, "owner": "Microsoft Edge", "title": "Beispielseite", "layer": 0, "alpha": 1.0,
          "rect": (-987, -1410, 733, -64)}
ANSWER = "normal;-2707;-1410;-987;-64\nincognito;-987;-1410;733;-64\n"


def _wait(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end and not pred():
        time.sleep(0.01)
    return pred()


def test_antwort_wird_gelesen_und_zugeordnet():
    answer = macbrowsers.parse_answer(ANSWER + "kaputt\n")
    assert answer == [(False, (-2707, -1410, -987, -64)), (True, (-987, -1410, 733, -64))]
    shifted = dict(PRIVAT, rect=(-986, -1409, 734, -63))              # Rundung: 1 Punkt daneben
    assert macbrowsers.match_private([NORMAL, shifted], answer) == {1473: False, 3713: True}
    stray = dict(NORMAL, id=9, rect=(0, 0, 400, 300))                 # kein passendes Fenster: vorsichtshalber privat
    assert macbrowsers.match_private([stray], answer) == {9: True}


def test_neue_fenster_gelten_bis_zur_pruefung_als_privat_dann_nur_das_private():
    calls = []
    gate = threading.Event()

    def run(script):
        calls.append(script)
        gate.wait(2)
        return True, ANSWER

    det = macbrowsers.PrivateWindowDetector(run=run)
    bundle = lambda pid: EDGE
    assert det.private_ids([NORMAL, PRIVAT], bundle) == {1473, 3713}   # noch ungeprueft: beide schwarz
    gate.set()
    assert _wait(lambda: det.private_ids([NORMAL, PRIVAT], bundle) == {3713})
    for _ in range(5):
        det.private_ids([NORMAL, PRIVAT], bundle)
    assert len(calls) == 1 and EDGE in calls[0]                        # je neuem Fenster nur einmal gefragt


def test_abgelehnte_steuerung_wird_einmal_gemeldet(caplog):
    det = macbrowsers.PrivateWindowDetector(run=lambda s: (False, "execution error: Not authorized (-1743)"))
    bundle = lambda pid: EDGE
    det.private_ids([PRIVAT], bundle)
    assert _wait(lambda: det.private_ids([PRIVAT], bundle) == set())
    assert any("Automation" in r.getMessage() for r in caplog.records)


def test_fehlschlag_wird_nicht_in_jedem_takt_wiederholt():
    calls = []
    det = macbrowsers.PrivateWindowDetector(run=lambda s: (calls.append(1), (False, "Zeitueberschreitung"))[1])
    bundle = lambda pid: EDGE
    for _ in range(20):
        assert det.private_ids([PRIVAT], bundle) == {3713}            # ungeprueft bleibt geschwaerzt
        time.sleep(0.01)
    assert len(calls) == 1


def test_andere_programme_werden_nie_gefragt():
    det = macbrowsers.PrivateWindowDetector(run=lambda s: pytest.fail("nicht fragen"))
    assert det.private_ids([dict(NORMAL, owner="Pages")], lambda pid: "com.apple.iWork.Pages") == set()


def test_privates_fenster_bekommt_die_windows_kennung_und_wird_geschwaerzt(monkeypatch):
    from zeitspur.config import Config

    det = macbrowsers.PrivateWindowDetector(run=lambda s: (True, ANSWER))
    monkeypatch.setattr(macutil, "_detector", det)
    monkeypatch.setattr(macutil, "_bundle_id", lambda pid: EDGE)
    wins = [dict(NORMAL), dict(PRIVAT)]
    macutil._mark_private([dict(w) for w in wins])
    assert _wait(lambda: det.private_ids(wins, lambda pid: EDGE) == {3713})
    marked = [dict(w) for w in wins]
    macutil._mark_private(marked)
    assert [w["title"] for w in marked] == ["Startseite", "Beispielseite [InPrivate]"]
    patterns = Config().title_patterns()
    assert any(p.search(marked[1]["title"]) for p in patterns)          # die Regel ab Werk greift
    assert not any(p.search(marked[0]["title"]) for p in patterns)
