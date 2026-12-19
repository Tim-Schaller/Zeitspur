"""Fokusfilter am Mac: Die Aufnahme pausiert in einem Fokus, oder sie läuft nur in einem Fokus.

Der Fokusfilter ist eine App-Intents-Erweiterung im App-Paket (mac/ZeitspurFokus). Man richtet ihn in den
Systemeinstellungen je Fokus ein (Fokus › Fokusfilter › Filter hinzufügen › Zeitspur) und wählt „Pausieren“ oder
„Erlauben“. macOS startet die Erweiterung bei jedem Wechsel eines solchen Fokus. Sie legt den Stand als
Darwin-Zustandswert unter NOTIFY_NAME ab: beim Einschalten den gewählten Wert, beim Ausschalten FREE.

Zeitspur abonniert diesen Namen mit notify_register_check. Solange das Abo besteht, hält macOS den Wert vor, und
notify_check sagt über gemeinsamen Speicher, ob er sich geändert hat: ein Speicherzugriff je Aufnahmetakt, kein
eigener Thread, kein zusätzliches Aufwecken. Gelesen wird der Wert erst nach einer Änderung.

Was sich ändert, während Zeitspur nicht läuft, kommt nicht an. Darum merkt sich Zeitspur den letzten bekannten
Stand in STATE_FILE im Datenordner und nimmt ihn beim Start wieder auf. Die Menüleiste nennt den Grund jeder
Fokuspause; den Fokus einmal aus- und wieder einschalten gleicht den Stand ab.

Jedes Programm dieses Benutzers könnte den Wert ebenfalls setzen. Das reicht aber nur für das, was es ohnehin
könnte (die Einstellungen in config.yaml ändern), und eine Pause ist die vorsichtige Richtung.
"""
from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

# Gemeinsam mit mac/ZeitspurFokus/Sources/ZeitspurFokus.swift - nur zusammen ändern
NOTIFY_NAME = "io.github.tim-schaller.Zeitspur.fokus"
UNKNOWN, FREE, PAUSE, RECORD = 0, 1, 2, 3
KNOWN = (FREE, PAUSE, RECORD)
STATE_NAMES = {UNKNOWN: "unbekannt", FREE: "kein Fokus mit Zeitspur-Filter", PAUSE: "Pausieren", RECORD: "Erlauben"}
STATE_FILE = "fokus.txt"
NOTIFY_STATUS_OK = 0

REASON_PAUSE = "Fokus pausiert die Aufnahme"
REASON_NOT_ALLOWED = "kein Fokus erlaubt die Aufnahme"


class _LibNotify:
    """Die Aufrufe aus libSystem (notify.h), mit denen Zeitspur den Fokusstand liest. Setzen tut ihn nur die
    Erweiterung."""

    def __init__(self) -> None:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        self._register_check = lib.notify_register_check
        self._register_check.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
        self._register_check.restype = ctypes.c_uint32
        self._check = lib.notify_check
        self._check.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        self._check.restype = ctypes.c_uint32
        self._get_state = lib.notify_get_state
        self._get_state.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint64)]
        self._get_state.restype = ctypes.c_uint32
        self._cancel = lib.notify_cancel
        self._cancel.argtypes = [ctypes.c_int]
        self._cancel.restype = ctypes.c_uint32

    def register(self, name: str) -> int | None:
        token = ctypes.c_int(0)
        if self._register_check(name.encode("ascii"), ctypes.byref(token)) != NOTIFY_STATUS_OK:
            return None
        return token.value

    def changed(self, token: int) -> bool:
        flag = ctypes.c_int(0)
        return self._check(token, ctypes.byref(flag)) == NOTIFY_STATUS_OK and flag.value != 0

    def state(self, token: int) -> int | None:
        value = ctypes.c_uint64(0)
        if self._get_state(token, ctypes.byref(value)) != NOTIFY_STATUS_OK:
            return None
        return value.value

    def close(self, token: int) -> None:
        self._cancel(token)


def _open() -> _LibNotify:
    return _LibNotify()     # Tests setzen hier eine Attrappe ein (conftest)


class FocusWatcher:
    """Hält das Abo und den zuletzt bekannten Fokusstand. Nur aus dem Aufnahme-Thread benutzen."""

    def __init__(self, state_path: Path, name: str = NOTIFY_NAME):
        self.state_path = state_path
        self.state = self._load()
        self._lib: _LibNotify | None = None
        self._token: int | None = None
        try:
            self._lib = _open()
            self._token = self._lib.register(name)
        except (OSError, AttributeError) as e:
            log.warning("Fokusfilter: libnotify nicht verfügbar (%s)", e)
        if self._token is None:
            log.warning("Fokusfilter: Abo nicht möglich, Fokuswechsel kommen nicht an")
        if self.state != UNKNOWN:
            log.info("Fokusfilter: zuletzt bekannter Stand %s", STATE_NAMES[self.state])

    def poll(self) -> int:
        """Aktueller Fokusstand (UNKNOWN, FREE, PAUSE oder RECORD). Liest den Wert nur nach einer Meldung."""
        if self._token is not None and self._lib is not None and self._lib.changed(self._token):
            value = self._lib.state(self._token)
            # 0 heißt: seit dem Abo nichts gesetzt (etwa direkt nach dem Start) - dann gilt der gemerkte Stand
            if value in KNOWN and value != self.state:
                log.info("Fokusfilter: %s", STATE_NAMES[value])
                self.state = value
                self._save()
        return self.state

    def close(self) -> None:
        if self._token is not None and self._lib is not None:
            try:
                self._lib.close(self._token)
            except OSError:
                pass
        self._token = None

    def _load(self) -> int:
        try:
            value = int(self.state_path.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return UNKNOWN
        return value if value in KNOWN else UNKNOWN

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(f"{self.state}\n", encoding="ascii")
            os.replace(tmp, self.state_path)
        except OSError as e:
            log.warning("Fokusfilter: Stand nicht gespeichert (%s)", e)


def pause_reason(state: int, record_only_in_focus: bool) -> str:
    """Grund, aus dem der Fokus die Aufnahme gerade anhält, oder "" wenn aufgenommen werden darf."""
    if state == PAUSE:
        return REASON_PAUSE
    if record_only_in_focus and state != RECORD:
        return REASON_NOT_ALLOWED
    return ""
