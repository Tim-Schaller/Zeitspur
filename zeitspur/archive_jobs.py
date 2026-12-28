"""Lange Archiv-Aufgaben (Export, Import) im Hintergrund, mit abfragbarem Stand fuer die Oberflaeche.

Export und Import dauern bei grossen Datenbanken Minuten. Die Oberflaeche startet die Aufgabe und fragt den Stand
im Takt ab (Bridge.archive_status). Passwoerter werden hier weder gespeichert noch protokolliert.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from .archive import ArchiveError

log = logging.getLogger(__name__)

Progress = Callable[[str, int, int], None]


class ArchiveJobs:
    """Hoechstens eine Aufgabe zugleich."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {"state": "idle", "kind": "", "stage": "", "done": 0, "total": 0,
                                       "message": "", "result": None, "serial": 0}
        self._thread: threading.Thread | None = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def busy(self) -> bool:
        with self._lock:
            return self._state["state"] == "running"

    def start(self, kind: str, work: Callable[[Progress], dict[str, Any]]) -> dict[str, Any]:
        """Startet `work(progress)` im Hintergrund. `work` liefert ein Ergebnis ({"message": ..., ...}) oder wirft
        ArchiveError (Meldung geht unveraendert an den Nutzer) bzw. eine andere Ausnahme (allgemeine Meldung)."""
        with self._lock:
            if self._state["state"] == "running":
                raise ArchiveError("Es laeuft schon eine Archiv-Aufgabe.")
            serial = self._state["serial"] + 1
            self._state = {"state": "running", "kind": kind, "stage": "Vorbereiten", "done": 0, "total": 0,
                           "message": "", "result": None, "serial": serial}

        def progress(stage: str, done: int, total: int) -> None:
            with self._lock:
                if self._state["serial"] == serial:
                    self._state.update(stage=stage, done=int(done), total=int(total))

        def run() -> None:
            try:
                result = work(progress) or {}
                final = {"state": "done", "message": str(result.get("message", "Fertig.")), "result": result}
            except ArchiveError as e:
                final = {"state": "error", "message": str(e), "result": None}
            except Exception:
                log.exception("Archiv-Aufgabe %s fehlgeschlagen", kind)
                final = {"state": "error", "result": None,
                         "message": "Unerwarteter Fehler - Einzelheiten stehen im Protokoll."}
            with self._lock:
                if self._state["serial"] == serial:
                    self._state.update(final)

        self._thread = threading.Thread(target=run, name=f"archive-{kind}", daemon=True)
        self._thread.start()
        return self.status()

    def join(self, timeout: float | None = None) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)
