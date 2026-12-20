"""Mac-Zeiten: wann der Mac an war - eingeschaltet, aufgeklappt oder aufgeweckt, zugeklappt, schlafen gelegt,
heruntergefahren. Auch rückwirkend und für Zeiten, in denen Zeitspur nicht lief. Gegenstück zu pc_times.py.

Zwei Quellen, beide ohne Adminrechte lesbar:
    Energie-Protokoll   /var/log/powermanagement/JJJJ.MM.TT.asl, je Tag eine Datei (dasselbe, was `pmset -g log`
                        zeigt). Daraus "Wake" (voll wach, auch "DarkWake to FullWake") und "Sleep" mit Grund:
                        'Clamshell Sleep' = Deckel zu, 'Idle Sleep' = von selbst eingeschlafen ... Dazu
                        "Display is turned off/on": Mit externem Monitor oder am Netzteil schläft der Mac oft gar
                        nicht, nur der Bildschirm geht aus - wie der moderne Standby unter Windows zählt das als aus.
                        "DarkWake" (kurz wach für Mail, Backups, Netz - Bildschirm aus) zählt nicht als an.
    Anmelde-Historie    wtmp über getutxent_wtmp(): Systemstart (BOOT_TIME) und Herunterfahren (SHUTDOWN_TIME),
                        sekundengenau. Das Energie-Protokoll kennt kein Herunterfahren.

Energie: `pmset -g log` liest das ganze Protokoll und braucht mehrere Sekunden Rechenzeit. Stattdessen fragt
Zeitspur die Tagesdateien einzeln mit `syslog -k` ab (nur Sleep/Wake/Start, rund 0,15 s je voller Tag) und merkt
sich das Ergebnis. Vergangene Tage ändern sich nicht mehr; die Datei von heute wird nur neu gelesen, wenn der Mac
seit dem letzten Lesen geschlafen hat (kern.sleeptime/kern.waketime).
"""
from __future__ import annotations

import ctypes
import json
import logging
import re
import subprocess
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from . import timeutil

log = logging.getLogger(__name__)

SOURCE = "pc_times"                  # dieselbe Quelle wie unter Windows: Zeitstrahl-Zeile "PC", Standort-Spur
LOG_DIR = Path("/var/log/powermanagement")
SYSLOG = "/usr/bin/syslog"
LOOKBACK_MS = 2 * 86_400_000         # so weit vor dem Fenster suchen, um den Zustand an dessen Beginn zu kennen
MIN_PERIOD_MS = 2 * 60_000           # kurzes Aufwachen (Mitteilung, Taste im Dunkeln) ist keine Arbeitszeit
DOMAIN_KEY = "com.apple.iokit.domain"
DOMAINS = ("Sleep", "Wake", "Notification")
BOOT_TIME, SHUTDOWN_TIME = 2, 11     # ut_type in <utmpx.h>
DISPLAY_OFF, DISPLAY_ON = "Bildschirm aus", "Bildschirm an"
MERGE_MS = 60_000                    # Bildschirm aus und gleich danach Ruhezustand: ein Wechsel, genauerer Grund

# Gründe aus dem Energie-Protokoll ("Entering Sleep state due to '…'") - unbekannte gelten als Ruhezustand
SLEEP_REASONS = {
    "Clamshell Sleep": "Deckel zu",
    "Idle Sleep": "Ruhezustand",
    "Software Sleep": "Ruhezustand",
    "Power Button Sleep": "Einschalttaste",
    "Low Power Sleep": "Akku leer",
    "Thermal Emergency Sleep": "Überhitzung",
}
_TIME = re.compile(r"\[Time (\d+)\]")
_NANO = re.compile(r"\[TimeNanoSec (\d+)\]")
_DOMAIN = re.compile(r"\[com\.apple\.iokit\.domain (\w+)\]")
_SLEEP_REASON = re.compile(r"Entering Sleep state due to '([^']*)'")


class MacTimesError(Exception):
    pass


@dataclass(frozen=True)
class Transition:
    ts_ms: int
    kind: str            # "on" | "off"
    reason: str


# ---------------------------------------------------------------- Energie-Protokoll

def parse_power_log(text: str) -> list[Transition]:
    """Ausgabe von `syslog -F raw` (eine Meldung je Zeile) -> Wechsel. Andere Meldungen werden übersprungen."""
    out: list[Transition] = []
    for line in text.splitlines():
        domain = _DOMAIN.search(line)
        seconds = _TIME.search(line)
        if not domain or not seconds or domain.group(1) not in DOMAINS:
            continue
        nano = _NANO.search(line)
        ts = int(seconds.group(1)) * 1000 + (int(nano.group(1)) // 1_000_000 if nano else 0)
        if domain.group(1) == "Notification":
            if "Display is turned off" in line:
                out.append(Transition(ts, "off", DISPLAY_OFF))
            elif "Display is turned on" in line:
                out.append(Transition(ts, "on", DISPLAY_ON))
        elif domain.group(1) == "Sleep":
            m = _SLEEP_REASON.search(line)
            out.append(Transition(ts, "off", SLEEP_REASONS.get(m.group(1) if m else "", "Ruhezustand")))
        else:
            message = line.split("[Message ", 1)[-1]
            if re.search(r"\blid\b", message):
                reason = "Deckel geöffnet"
            elif "pwrbtn" in message:
                reason = "Einschalttaste"
            else:
                reason = "Aufwachen"
            out.append(Transition(ts, "on", reason))
    return out


def read_power_day(path: Path) -> list[Transition]:
    """Eine Tagesdatei lesen: nur Sleep, Wake und Mitteilungen (die Datei besteht sonst fast nur aus Assertions)."""
    args = [SYSLOG, "-f", str(path), "-F", "raw"]
    for i, domain in enumerate(DOMAINS):
        args += (["-o"] if i else []) + ["-k", DOMAIN_KEY, domain]
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=30, errors="replace")
    except (OSError, subprocess.SubprocessError) as e:
        raise MacTimesError(f"Energie-Protokoll nicht lesbar: {e}") from e
    if res.returncode != 0:
        raise MacTimesError(f"Energie-Protokoll nicht lesbar ({path.name})")
    return parse_power_log(res.stdout)


def day_file(day: date) -> Path:
    return LOG_DIR / f"{day:%Y.%m.%d}.asl"


# ---------------------------------------------------------------- Anmelde-Historie (wtmp)

class _Timeval(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_int32)]


class _Utmpx(ctypes.Structure):
    _fields_ = [("ut_user", ctypes.c_char * 256), ("ut_id", ctypes.c_char * 4), ("ut_line", ctypes.c_char * 32),
                ("ut_pid", ctypes.c_int32), ("ut_type", ctypes.c_short), ("ut_tv", _Timeval),
                ("ut_host", ctypes.c_char * 256), ("ut_pad", ctypes.c_uint32 * 16)]


_wtmp_lock = threading.Lock()


def read_boot_history(since_ms: int) -> list[Transition]:
    """Systemstarts und Herunterfahren seit since_ms (neueste zuerst gelesen, aufsteigend geliefert)."""
    libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    libc.setutxent_wtmp.argtypes = [ctypes.c_int]
    libc.setutxent_wtmp.restype = None
    libc.getutxent_wtmp.restype = ctypes.POINTER(_Utmpx)
    libc.endutxent_wtmp.restype = None
    out: list[Transition] = []
    with _wtmp_lock:                       # getutxent_wtmp hat einen globalen Lesezeiger
        libc.setutxent_wtmp(0)            # 0: rückwärts, die neuesten zuerst
        try:
            while True:
                entry = libc.getutxent_wtmp()
                if not entry:
                    break
                u = entry.contents
                ts = u.ut_tv.tv_sec * 1000 + u.ut_tv.tv_usec // 1000
                if u.ut_type not in (BOOT_TIME, SHUTDOWN_TIME):
                    continue
                if ts < since_ms:
                    break
                out.append(Transition(ts, "on" if u.ut_type == BOOT_TIME else "off",
                                      "Start" if u.ut_type == BOOT_TIME else "Herunterfahren"))
        finally:
            libc.endutxent_wtmp()
    return sorted(out, key=lambda t: t.ts_ms)


# ---------------------------------------------------------------- Zeiten bauen

def _merge_display(transitions: list[Transition]) -> list[Transition]:
    """Bildschirm aus, Sekunden später Deckel zu: ein Wechsel zur Zeit des Bildschirms, mit dem Grund des Schlafs.
    Ebenso Bildschirm an und gleich danach das Aufwachen. Ging nur der Bildschirm kurz aus (unter MIN_PERIOD_MS),
    nachdem er eine Weile an war, läuft die Zeit am Stück weiter. Nachts leuchtet er dagegen oft nur 30 Sekunden
    auf (Mitteilungen) - solche Blitze bleiben einzeln und fallen weg."""
    out: list[Transition] = []
    on_since: int | None = None
    for t in sorted(transitions, key=lambda t: (t.ts_ms, 0 if t.kind == "off" else 1)):
        prev = out[-1] if out else None
        if (prev and prev.kind == "off" and prev.reason == DISPLAY_OFF and t.kind == "on" and t.reason == DISPLAY_ON
                and t.ts_ms - prev.ts_ms < MIN_PERIOD_MS and on_since is not None
                and prev.ts_ms - on_since >= MIN_PERIOD_MS):
            out.pop()
            continue
        if t.kind == "on" and (prev is None or prev.kind == "off"):
            on_since = t.ts_ms
        if (prev and prev.kind == t.kind and prev.reason in (DISPLAY_OFF, DISPLAY_ON)
                and t.reason not in (DISPLAY_OFF, DISPLAY_ON, "Start") and t.ts_ms - prev.ts_ms <= MERGE_MS):
            out[-1] = Transition(prev.ts_ms, t.kind, t.reason)
            continue
        out.append(t)
    return out


def periods(transitions: list[Transition], now_ms: int) -> list[dict]:
    """Zeiten, in denen der Mac an war, als Zeilen für calendar_events (Format wie pc_times.periods)."""
    rows: list[dict] = []
    start: int | None = None
    reason = ""
    last = 0

    def emit(end_ms: int, end_reason: str | None) -> None:
        if start is None or end_ms - start < MIN_PERIOD_MS:
            return
        in_progress = end_reason is None
        subject = f"PC an (seit {reason})" if in_progress else f"PC an ({reason} → {end_reason})"
        rows.append({"ext_id": f"pc-{start}", "ts_start": start, "ts_end": end_ms, "subject": subject,
                     "location": None, "organizer": None, "attendees": None, "category": "pc_on",
                     "extra": json.dumps({"start_reason": reason, "end_reason": end_reason,
                                          "in_progress": in_progress}, ensure_ascii=False)})

    for t in _merge_display(transitions):   # sortiert: bei gleicher Zeit zuerst das Ende, dann der Beginn
        if t.kind == "on":
            if start is not None and t.reason == "Start":
                emit(last, "unerwartet beendet")   # neuer Systemstart ohne Herunterfahren davor
                start = None
            if start is None:
                start, reason = t.ts_ms, t.reason
        elif start is not None:
            emit(t.ts_ms, t.reason)
            start = None
        last = t.ts_ms
    if start is not None:
        emit(max(now_ms, last), None)
    return rows


def _sleep_stamp() -> tuple[str, str]:
    """Ändert sich, sobald der Mac geschlafen hat oder aufgewacht ist."""
    out = []
    for name in ("kern.sleeptime", "kern.waketime"):
        try:
            out.append(subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True,
                                      timeout=5).stdout.strip())
        except (OSError, subprocess.SubprocessError):
            out.append("")
    return out[0], out[1]


class MacTimes:
    """Liest und merkt sich die Tagesdateien; eine Instanz je Plugin (Prozess-Lebensdauer)."""

    def __init__(self) -> None:
        self._days: dict[date, tuple[tuple, list[Transition]]] = {}
        self._lock = threading.Lock()

    def _day(self, day: date, today: date, stamp: tuple[str, str]) -> list[Transition]:
        path = day_file(day)
        try:
            st = path.stat()
        except OSError:
            return []
        # Vergangene Tage sind fertig geschrieben; heute zählt nur, ob der Mac inzwischen geschlafen hat.
        key = ("heute", stamp) if day == today else ("fertig", st.st_size, st.st_mtime_ns)
        cached = self._days.get(day)
        if cached and cached[0] == key:
            return cached[1]
        transitions = read_power_day(path)
        self._days[day] = (key, transitions)
        return transitions

    def fetch(self, window_start: int, window_end: int, now_ms: int | None = None) -> list[dict]:
        now_ms = timeutil.now_ms() if now_ms is None else now_ms
        lo = window_start - LOOKBACK_MS
        hi = min(window_end, now_ms)
        if hi <= lo:
            return []
        today = date.today()
        first = datetime.fromtimestamp(lo / 1000).date()
        last = datetime.fromtimestamp(hi / 1000).date()
        stamp = _sleep_stamp()
        transitions: list[Transition] = []
        with self._lock:
            day = first
            while day <= last:
                transitions += [t for t in self._day(day, today, stamp) if lo <= t.ts_ms < hi]
                day += timedelta(days=1)
            for old in [d for d in self._days if d < first - timedelta(days=30)]:
                del self._days[old]
        transitions += [t for t in read_boot_history(lo) if t.ts_ms < hi]
        rows = periods(transitions, hi)
        return [r for r in rows if r["ts_end"] >= window_start and r["ts_start"] < window_end]


def access_reason() -> str | None:
    if not Path(SYSLOG).exists():
        return "Das Energie-Protokoll von macOS lässt sich auf diesem Mac nicht lesen (syslog fehlt)."
    if not LOG_DIR.is_dir():
        return "Das Energie-Protokoll von macOS fehlt (/var/log/powermanagement)."
    return None
