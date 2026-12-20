"""WLAN-Netze und Mac-Standort: mitgeschriebene Verbindungen, Ortung als Sampler, Freigaben (erfundene Daten)."""
import json
import plistlib
import sys
from pathlib import Path

import pytest

from zeitspur import maclocation, macwifi, plugins, windows_location
from zeitspur.windows_location import Fix

S = 1_000
MIN = 60 * S
T = 1_790_000_000_000


def _wifi_rows(storage):
    return sorted((e for e in storage.events_between(T - 1, T + 10 ** 9) if e["source"] == "wifi"),
                  key=lambda e: e["ts_start"])


def test_verbindungen_werden_mitgeschrieben_und_benannt(storage):
    now_ssid = ["Firma-WLAN"]
    rec = macwifi.WifiRecorder(read=lambda: now_ssid[0])
    places = {"firmawlan": "Büro", "handyhotspot": "-"}
    t = T
    while t <= T + 20 * MIN:
        rec.observe(storage, t, places)
        t += 5 * S
    rows = _wifi_rows(storage)
    assert len(rows) == 1 and rows[0]["subject"] == "Büro (WLAN Firma-WLAN)" and rows[0]["category"] == "wifi"
    assert json.loads(rows[0]["extra"]) == {"ssid": "Firma-WLAN", "profile": None, "in_progress": True,
                                            "place": "Büro"}
    now_ssid[0] = "Handy-Hotspot"                                   # Netzwechsel
    for k in range(1, 30):
        rec.observe(storage, T + 20 * MIN + k * 5 * S, places)
    rows = _wifi_rows(storage)
    assert json.loads(rows[0]["extra"])["in_progress"] is False
    assert rows[0]["ts_end"] > T + 19 * MIN
    assert rows[1]["subject"] == "WLAN: Handy-Hotspot" and "place" not in json.loads(rows[1]["extra"])


def test_ruhezustand_beendet_die_verbindung_und_kurze_netze_fallen_weg(storage):
    rec = macwifi.WifiRecorder(read=lambda: "Zuhause")
    for k in range(0, 13):                                          # eine Minute
        rec.observe(storage, T + k * 5 * S, {})
    rec.observe(storage, T + 60 * MIN, {})                          # eine Stunde später: hat geschlafen
    rows = _wifi_rows(storage)
    assert rows[0]["ts_end"] <= T + MIN and json.loads(rows[0]["extra"])["in_progress"] is False
    blink = macwifi.WifiRecorder(read=lambda: "Café")
    blink.observe(storage, T + 3 * 3600 * S, {})
    blink.observe(storage, T + 3 * 3600 * S + 10 * S, {})
    assert len(_wifi_rows(storage)) == 1                             # unter 30 s: nichts vom Café


def test_nachgesehen_wird_nur_alle_30_sekunden(storage):
    calls = []
    rec = macwifi.WifiRecorder(read=lambda: calls.append(1) or "Zuhause")
    for k in range(0, 13):
        rec.observe(storage, T + k * 5 * S, {})
    assert len(calls) == 3                                           # 0 s, 30 s, 60 s


class FakeService:
    def __init__(self, fix=None):
        self.fix = fix
        self.started = 0
        self.stopped = 0

    def start_updates(self):
        self.started += 1

    def stop_updates(self):
        self.stopped += 1

    def latest(self):
        return self.fix


def test_sampler_startet_die_ortung_einmal_und_ortet_nach_dem_aufwachen_neu():
    service = FakeService(Fix(T, 48.1, 11.5, 40.0))
    sampler = maclocation.Sampler(service)
    assert sampler.read() == Fix(T, 48.1, 11.5, 40.0) and sampler.read() is not None
    assert service.started == 1
    sampler.restart()
    assert service.stopped == 1
    sampler.read()
    assert service.started == 2
    sampler.close()
    assert sampler.read() is None


def test_standort_wird_wie_unter_windows_zu_aufenthalten(storage):
    rec = windows_location.LocationRecorder(sampler=maclocation.Sampler(FakeService(Fix(T, 48.1, 11.5, 40.0))))
    t = T
    while t <= T + 30 * MIN:
        rec.observe(storage, t, interval_ms=5 * MIN)
        t += 5 * S
    rows = [e for e in storage.events_between(T - 1, T + 10 ** 9) if e["source"] == "windows_location"]
    assert len(rows) == 1 and rows[0]["category"] == "visit"
    assert json.loads(rows[0]["extra"])["latitude"] == 48.1


def test_ohne_begruendungstext_keine_ortung(monkeypatch):
    monkeypatch.setattr(maclocation, "has_usage_description", lambda: False)
    monkeypatch.setattr(maclocation, "_corelocation", lambda: pytest.fail("CoreLocation darf nicht laden"))
    service = maclocation.LocationService()
    assert service.status() is None
    assert "installierte Zeitspur-App" in maclocation.access_reason(service)
    service.request_authorization()
    service.start_updates()
    assert service._thread is None                                    # kein Ortungs-Thread


@pytest.mark.parametrize("status, text", [(maclocation.DENIED, "Ortungsdienste"), (maclocation.RESTRICTED, "gesperrt"),
                                          (maclocation.NOT_DETERMINED, None), (maclocation.AUTHORIZED_ALWAYS, None)])
def test_freigabe_status(monkeypatch, status, text):
    class Service:
        def status(self):
            return status

    class Manager:
        @staticmethod
        def locationServicesEnabled():
            return True

    monkeypatch.setattr(maclocation, "_corelocation", lambda: {"CLLocationManager": Manager})
    reason = maclocation.access_reason(Service())
    assert (reason is None) if text is None else (text in reason)


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac-Plugins")
def test_wlan_und_standort_sind_mac_gegenstuecke_mit_freigabe_im_app_paket():
    wifi_p, loc_p = plugins.get("wifi"), plugins.get("windows_location")
    assert wifi_p.mac and wifi_p.observes and loc_p.mac and loc_p.name == "Mac-Standort"
    assert wifi_p.lane == loc_p.lane == "Orte"
    assert loc_p.clean_settings({"interval_min": "10"}) == {"interval_min": 10}     # wie unter Windows
    with pytest.raises(ValueError, match="1 bis 60"):
        loc_p.clean_settings({"interval_min": "0"})
    root = Path(__file__).resolve().parents[1]
    spec = (root / "zeitspur-mac.spec").read_text(encoding="utf-8")
    assert maclocation.USAGE_KEY in spec and "NSLocationWhenInUseUsageDescription" in spec
    ent = plistlib.loads((root / "mac" / "Zeitspur.entitlements").read_bytes())
    assert ent.get("com.apple.security.personal-information.location") is True
