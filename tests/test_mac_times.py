"""Mac-Zeiten: Energie-Protokoll und Anmelde-Historie -> Zeiten, in denen der Mac an war (erfundene Daten)."""
import json
import sys
from datetime import date, datetime

import pytest

from zeitspur import mactimes
from zeitspur.mactimes import DISPLAY_OFF, DISPLAY_ON, Transition

MIN = 60_000
H = 60 * MIN
T = 1_790_000_000_000


def _line(ts_ms, domain, message):
    return (f"[ASLMessageID 1] [Time {ts_ms // 1000}] [TimeNanoSec {(ts_ms % 1000) * 1_000_000}] [Level 5] "
            f"[Sender powerd] [Message {message}] [com.apple.iokit.domain {domain}] [uuid 0000]")


def test_protokollzeilen_werden_zu_wechseln():
    text = "\n".join([
        "NOTE:  Most system logs have moved to a new logging system.",
        _line(T, "Wake", "Wake from Deep Idle [CDNVA] : due to smc.sysState.Wake lid MTP.comm/HID Activity"),
        _line(T + H, "Wake", "Wake from Deep Idle [CDNVA] : due to SMC.OutboxNotEmpty pwrbtn/UserActivity Assertion"),
        _line(T + 2 * H, "Wake", "DarkWake to FullWake from Deep Idle [CDNVA] : due to UserActivity Assertion"),
        _line(T + 3 * H + 250, "Sleep", "Entering Sleep state due to 'Clamshell Sleep':TCPKeepAlive=active"),
        _line(T + 4 * H, "Sleep", "Entering Sleep state due to 'Idle Sleep':TCPKeepAlive=active"),
        _line(T + 5 * H, "Sleep", "Entering Sleep state due to 'Etwas Neues':TCPKeepAlive=active"),
        _line(T + 6 * H, "Notification", "Display is turned off"),
        _line(T + 7 * H, "Notification", "Display is turned on"),
        _line(T + 8 * H, "Notification", "Etwas anderes"),
        _line(T + 9 * H, "DarkWake", "DarkWake from Deep Idle [CDN] : due to RTC/Maintenance"),
    ])
    assert mactimes.parse_power_log(text) == [
        Transition(T, "on", "Deckel geöffnet"),
        Transition(T + H, "on", "Einschalttaste"),
        Transition(T + 2 * H, "on", "Aufwachen"),
        Transition(T + 3 * H + 250, "off", "Deckel zu"),
        Transition(T + 4 * H, "off", "Ruhezustand"),
        Transition(T + 5 * H, "off", "Ruhezustand"),
        Transition(T + 6 * H, "off", DISPLAY_OFF),
        Transition(T + 7 * H, "on", DISPLAY_ON),
    ]


def test_zeiten_mit_start_deckel_und_herunterfahren():
    rows = mactimes.periods([
        Transition(T, "on", "Start"),
        Transition(T + 2 * H, "off", "Deckel zu"),
        Transition(T + 3 * H, "on", "Deckel geöffnet"),
        Transition(T + 3 * H + 30_000, "off", "Ruhezustand"),        # kurz wach: fällt weg
        Transition(T + 4 * H, "on", "Aufwachen"),
        Transition(T + 6 * H, "off", "Herunterfahren"),
    ], now_ms=T + 20 * H)
    assert [(r["ts_start"], r["ts_end"], r["subject"]) for r in rows] == [
        (T, T + 2 * H, "PC an (Start → Deckel zu)"),
        (T + 4 * H, T + 6 * H, "PC an (Aufwachen → Herunterfahren)")]
    assert all(r["category"] == "pc_on" for r in rows)
    assert json.loads(rows[0]["extra"]) == {"start_reason": "Start", "end_reason": "Deckel zu", "in_progress": False}


def test_start_ohne_herunterfahren_und_laufende_zeit():
    rows = mactimes.periods([
        Transition(T, "on", "Start"),
        Transition(T + H, "off", DISPLAY_OFF),
        Transition(T + 2 * H, "on", DISPLAY_ON),
        Transition(T + 3 * H, "on", "Start"),                         # Neustart ohne Herunterfahren davor
    ], now_ms=T + 5 * H)
    # Die Zeit ab "Bildschirm an" endet beim letzten bekannten Wechsel - hier sofort, also fällt sie weg.
    assert [(r["ts_start"], r["ts_end"], r["subject"]) for r in rows] == [
        (T, T + H, "PC an (Start → Bildschirm aus)"),
        (T + 3 * H, T + 5 * H, "PC an (seit Start)")]
    assert json.loads(rows[-1]["extra"])["in_progress"] is True
    rows = mactimes.periods([Transition(T, "on", "Start"), Transition(T + H, "on", "Deckel geöffnet"),
                             Transition(T + 2 * H, "on", "Start")], now_ms=T + 3 * H)
    assert rows[0]["subject"] == "PC an (Start → unerwartet beendet)" and rows[0]["ts_end"] == T + H


def test_bildschirm_aus_und_gleich_danach_deckel_zu_ist_ein_wechsel():
    rows = mactimes.periods([
        Transition(T, "on", DISPLAY_ON),
        Transition(T + 5_000, "on", "Deckel geöffnet"),              # genauerer Grund, frühere Zeit
        Transition(T + H, "off", DISPLAY_OFF),
        Transition(T + H + 2_000, "off", "Deckel zu"),
    ], now_ms=T + 3 * H)
    assert [(r["ts_start"], r["ts_end"], r["subject"]) for r in rows] == [
        (T, T + H, "PC an (Deckel geöffnet → Deckel zu)")]


def test_kurz_dunkler_bildschirm_unterbricht_die_arbeit_nicht():
    rows = mactimes.periods([
        Transition(T, "on", "Aufwachen"),
        Transition(T + H, "off", DISPLAY_OFF),
        Transition(T + H + 40_000, "on", DISPLAY_ON),                # 40 s dunkel: läuft weiter
        Transition(T + 2 * H, "off", DISPLAY_OFF),
        Transition(T + 2 * H + 10 * MIN, "on", DISPLAY_ON),          # 10 min: neue Zeit
        Transition(T + 3 * H, "off", "Ruhezustand"),
    ], now_ms=T + 4 * H)
    assert [(r["ts_start"], r["ts_end"]) for r in rows] == [(T, T + 2 * H), (T + 2 * H + 10 * MIN, T + 3 * H)]


def test_naechtliches_aufleuchten_bleibt_einzeln_und_faellt_weg():
    """Mitteilungen lassen den Bildschirm nachts 30 s aufleuchten, mit Sekunden dazwischen - das ist keine Arbeit."""
    blips = []
    t = T
    for _ in range(6):
        blips += [Transition(t, "on", DISPLAY_ON), Transition(t + 30_000, "off", DISPLAY_OFF)]
        t += 33_000
    assert mactimes.periods(blips, now_ms=T + 2 * H) == []


def test_fetch_liest_vergangene_tage_einmal_und_heute_nur_nach_dem_schlafen(monkeypatch, tmp_path):
    today = date(2026, 9, 10)
    noon = int(datetime(2026, 9, 10, 12).timestamp() * 1000)
    reads = []
    for name in ("2026.09.08.asl", "2026.09.09.asl", "2026.09.10.asl"):
        (tmp_path / name).write_text("x")

    def read(path):
        reads.append(path.name)
        if path.name == "2026.09.10.asl":
            return [Transition(noon - 3 * H, "on", "Deckel geöffnet")]
        return []

    stamp = ["schlaf-1"]
    monkeypatch.setattr(mactimes, "LOG_DIR", tmp_path)
    monkeypatch.setattr(mactimes, "read_power_day", read)
    monkeypatch.setattr(mactimes, "read_boot_history", lambda since: [])
    monkeypatch.setattr(mactimes, "_sleep_stamp", lambda: (stamp[0], "wach"))

    class Today(date):
        @classmethod
        def today(cls):
            return today

    monkeypatch.setattr(mactimes, "date", Today)
    times = mactimes.MacTimes()
    day_start = int(datetime(2026, 9, 10).timestamp() * 1000)
    rows = times.fetch(day_start, day_start + 24 * H, now_ms=noon)
    assert [(r["ts_start"], r["ts_end"], r["subject"]) for r in rows] == [
        (noon - 3 * H, noon, "PC an (seit Deckel geöffnet)")]
    assert sorted(reads) == ["2026.09.08.asl", "2026.09.09.asl", "2026.09.10.asl"]
    times.fetch(day_start, day_start + 24 * H, now_ms=noon + H)
    assert len(reads) == 3                                           # nichts neu gelesen
    stamp[0] = "schlaf-2"
    times.fetch(day_start, day_start + 24 * H, now_ms=noon + 2 * H)
    assert reads[3:] == ["2026.09.10.asl"]                           # nur heute, weil der Mac geschlafen hat


@pytest.mark.skipif(sys.platform != "darwin", reason="Anmelde-Historie von macOS")
def test_anmelde_historie_liefert_den_letzten_systemstart():
    """Liest wtmp wirklich (nur Zeitpunkte von Start und Herunterfahren, nichts Persönliches)."""
    import subprocess

    boot = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout
    boot_s = int(boot.split("sec = ")[1].split(",")[0])
    found = mactimes.read_boot_history((boot_s - 60) * 1000)
    assert any(t.kind == "on" and t.reason == "Start" and abs(t.ts_ms // 1000 - boot_s) <= 2 for t in found)
