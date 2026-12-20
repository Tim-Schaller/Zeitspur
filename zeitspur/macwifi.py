"""WLAN-Netze am Mac: mit welchem Funknetz der Mac wann verbunden war - als Ortshinweis ohne GPS. Gegenstück zu
wifi.py (dort aus dem WLAN-Protokoll von Windows); Zeilen, Ortszuordnung ("Netzname = Ort") und Vergleich der
Netznamen kommen unverändert von dort.

macOS führt kein lesbares WLAN-Protokoll. Zeitspur fragt deshalb selbst nach (CoreWLAN, CWInterface.ssid), solange
es läuft: alle CHECK_MS und gleich nach dem Aufwachen. Rückwirkend gibt es nichts. Den Netznamen gibt macOS nur
Programmen mit Ortungsfreigabe heraus (maclocation) - ohne sie bleibt er leer.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from typing import Any

from . import wifi

log = logging.getLogger(__name__)

SOURCE = "wifi"                     # dieselbe Quelle wie unter Windows: Standort-Spur, Ortsnamen
CHECK_MS = 30_000                   # so oft wird nachgesehen
WRITE_MS = 5 * 60_000               # eine laufende Verbindung wird höchstens so oft verlängert (Datenbank)
SLEEP_GAP_MS = 120_000              # so lange ohne Blick: der Mac hat geschlafen, die Verbindung endete davor

_lock = threading.Lock()
_wlan: dict[str, Any] | None = None


def _corewlan() -> dict[str, Any]:
    global _wlan
    with _lock:
        if _wlan is None:
            import objc
            ns: dict[str, Any] = {}
            objc.loadBundle("CoreWLAN", ns, bundle_path="/System/Library/Frameworks/CoreWLAN.framework",
                            scan_classes=True)
            _wlan = ns
        return _wlan


def has_interface() -> bool:
    try:
        return _corewlan()["CWWiFiClient"].sharedWiFiClient().interface() is not None
    except Exception:
        return False


def read_ssid() -> str | None:
    """Name des verbundenen WLANs - None ohne Verbindung, bei ausgeschaltetem WLAN oder ohne Ortungsfreigabe."""
    iface = _corewlan()["CWWiFiClient"].sharedWiFiClient().interface()
    ssid = iface.ssid() if iface is not None else None
    return str(ssid) if ssid else None


@dataclass
class _Connection:
    ssid: str
    start_ms: int
    last_ms: int
    written_ms: int = 0


def build_row(c: _Connection, places: dict[str, str], *, in_progress: bool) -> dict:
    """Eine Verbindung als Zeile - Betreff, Ort und Zusatzangaben wie wifi.connections."""
    place = places.get(wifi.ssid_key(c.ssid))
    if place == wifi.NO_PLACE:
        place = None
    extra: dict[str, Any] = {"ssid": c.ssid, "profile": None, "in_progress": in_progress}
    if place:
        extra["place"] = place
    return {"ext_id": f"wifi-mac-{c.start_ms}", "ts_start": c.start_ms, "ts_end": c.last_ms,
            "subject": f"{place} (WLAN {c.ssid})" if place else f"WLAN: {c.ssid}",
            "location": place or c.ssid, "organizer": None, "attendees": None, "category": "wifi",
            "extra": json.dumps(extra, ensure_ascii=False)}


class WifiRecorder:
    """Schreibt die WLAN-Verbindungen mit: eine Zeile je Netz und Verbindung, laufend verlängert."""

    def __init__(self, read=read_ssid) -> None:
        self._read = read
        self._current: _Connection | None = None
        self._last_tick = 0
        self._next_check = 0

    def observe(self, storage, now_ms: int, places: dict[str, str]) -> int:
        slept = bool(self._last_tick) and now_ms - self._last_tick > SLEEP_GAP_MS
        self._last_tick = now_ms
        written = 0
        if slept and self._current is not None:
            written += self._close(storage, places)          # endete spätestens beim Einschlafen
        if now_ms < self._next_check and not slept:
            return written
        self._next_check = now_ms + CHECK_MS
        ssid = self._read()
        c = self._current
        if c is not None and ssid != c.ssid:
            c.last_ms = now_ms
            written += self._close(storage, places)
            c = None
        if ssid is None:
            return written
        if c is None:
            c = self._current = _Connection(ssid, now_ms, now_ms)
        c.last_ms = now_ms
        if c.last_ms - c.start_ms >= wifi.MIN_CONNECTION_MS and now_ms - c.written_ms >= WRITE_MS:
            storage.upsert_event(SOURCE, build_row(c, places, in_progress=True))
            c.written_ms = now_ms
            written += 1
        return written

    def _close(self, storage, places: dict[str, str]) -> int:
        c, self._current = self._current, None
        if c is None or c.last_ms - c.start_ms < wifi.MIN_CONNECTION_MS:
            return 0
        storage.upsert_event(SOURCE, build_row(c, places, in_progress=False))
        return 1
