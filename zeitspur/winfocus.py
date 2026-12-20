"""Fokus-Sitzungen von Windows 11 (Einstellungen › System › Fokus) für die Aufnahme.

Windows kennt anders als macOS keine Fokusfilter je App. Es meldet nur, ob gerade eine Fokus-Sitzung läuft:
Windows.UI.Shell.FocusSessionManager mit IsFocusActive und dem Ereignis IsFocusActiveChanged - zum Lesen ohne
besondere Freigabe. Daraus macht Zeitspur zwei Einstellungen:
- pause_in_focus: während einer Fokus-Sitzung nicht aufnehmen,
- record_only_in_focus: nur während einer Fokus-Sitzung aufnehmen.

Energie: Der Zustand kommt als Ereignis von Windows, Zeitspur fragt nicht in Schleife. Angelegt wird der Wächter
erst, wenn eine der Einstellungen an ist.
Fehlt die Schnittstelle (Windows 10, ältere Builds), gilt der Fokus als unbekannt und hält nichts an.
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)

REASON_PAUSE = "Windows-Fokus läuft"
REASON_NOT_ALLOWED = "keine Fokus-Sitzung"


class FocusWatcher:
    """Hält den Fokus-Zustand aktuell: True (Sitzung läuft), False (keine) oder None (nicht verfügbar)."""

    def __init__(self, manager_factory=None):
        self._lock = threading.Lock()
        self._manager = None
        self._token = None
        self._active: bool | None = None
        try:
            self._manager = (manager_factory or _default_manager)()
        except Exception:
            log.info("Fokus-Sitzungen von Windows sind hier nicht verfügbar", exc_info=True)
            return
        if self._manager is None:
            log.info("Fokus-Sitzungen von Windows werden hier nicht unterstützt")
            return
        try:
            self._token = self._manager.add_is_focus_active_changed(self._changed)
        except Exception:
            log.debug("Fokus-Ereignis nicht abonniert", exc_info=True)
        self._read()

    def _read(self) -> None:
        try:
            active = bool(self._manager.is_focus_active)
        except Exception:
            log.debug("Fokus-Zustand nicht lesbar", exc_info=True)
            active = None
        with self._lock:
            if active != self._active:
                log.info("Windows-Fokus: %s", {True: "an", False: "aus", None: "unbekannt"}[active])
            self._active = active

    def _changed(self, sender, args) -> None:
        self._read()

    def poll(self) -> bool | None:
        with self._lock:
            return self._active

    def close(self) -> None:
        if self._manager is not None and self._token is not None:
            try:
                self._manager.remove_is_focus_active_changed(self._token)
            except Exception:
                log.debug("Fokus-Ereignis nicht abgemeldet", exc_info=True)
        self._manager = self._token = None


def _default_manager():
    from winrt.windows.ui.shell import FocusSessionManager

    if not FocusSessionManager.is_supported:
        return None
    return FocusSessionManager.get_default()


def pause_reason(active: bool | None, pause_in_focus: bool, record_only_in_focus: bool) -> str:
    """Grund, aus dem der Fokus die Aufnahme gerade anhält, oder "" wenn aufgenommen werden darf.
    Unbekannter Zustand hält nie an - sonst stünde die Aufnahme auf Rechnern ohne Fokus-Funktion still."""
    if active is None:
        return ""
    if active and pause_in_focus:
        return REASON_PAUSE
    if record_only_in_focus and not active:
        return REASON_NOT_ALLOWED
    return ""
