"""Ortung am Mac (CoreLocation): Standort dieses Macs für das Plugin "Mac-Standort" - und die Freigabe, ohne die
macOS auch den WLAN-Namen nicht herausgibt (Plugin "WLAN-Netze"). Gegenstück zu windows_location.py; Aufenthalte,
Speichern und Neuberechnen übernimmt unverändert windows_location.LocationRecorder, hier entsteht nur der Sampler.

Ein CLLocationManager liefert seine Meldungen an die Run-Loop des Threads, auf dem er entstand. Dafür hat der
Ortungsdienst einen eigenen Thread, der im Leerlauf schläft (kein Takt). macOS ortet einen Mac über die WLAN-Netze
der Umgebung; verlangt wird "auf 100 m genau" und eine neue Meldung erst nach 100 m Bewegung - das hält die Ortung
sparsam.

Freigabe: macOS fragt einmal "Zeitspur möchte Ihren Standort verwenden". Fragen darf nur ein Programm mit
Begründungstext in der Info.plist (NSLocationUsageDescription) und - mit Hardened Runtime - der Berechtigung
com.apple.security.personal-information.location. Die Entwicklungs-Instanz aus dem Quelltext hat beides nicht; dort
melden sich beide Plugins als nicht verfügbar.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from .windows_location import Fix

log = logging.getLogger(__name__)

SOURCE = "windows_location"           # dieselbe Quelle wie unter Windows: Standort-Spur, Zeile "Orte"
USAGE_KEY = "NSLocationUsageDescription"
NOT_DETERMINED, RESTRICTED, DENIED, AUTHORIZED_ALWAYS, AUTHORIZED_WHEN_IN_USE = 0, 1, 2, 3, 4
ACCURACY_M = 100.0                    # kCLLocationAccuracyHundredMeters
DISTANCE_FILTER_M = 100.0
SETTINGS_HINT = "Systemeinstellungen › Datenschutz & Sicherheit › Ortungsdienste: Zeitspur einschalten."

_lock = threading.Lock()
_cl: dict[str, Any] | None = None
_delegate_class = None


def has_usage_description() -> bool:
    try:
        from Foundation import NSBundle
    except ImportError:
        return False
    return bool(NSBundle.mainBundle().objectForInfoDictionaryKey_(USAGE_KEY))


def _corelocation() -> dict[str, Any]:
    global _cl
    with _lock:
        if _cl is None:
            import objc
            ns: dict[str, Any] = {}
            objc.loadBundle("CoreLocation", ns, bundle_path="/System/Library/Frameworks/CoreLocation.framework",
                            scan_classes=True)
            _cl = ns
        return _cl


def _delegate():
    """Die Objective-C-Klasse für Meldungen des CLLocationManager (einmal je Prozess)."""
    global _delegate_class
    if _delegate_class is None:
        from Foundation import NSObject

        class ZeitspurLocationDelegate(NSObject):
            def locationManager_didUpdateLocations_(self, manager, locations):
                if locations:
                    self.service._received(locations[-1])

            def locationManager_didFailWithError_(self, manager, error):
                log.debug("Ortung: %s", error)

            def locationManagerDidChangeAuthorization_(self, manager):
                self.service._authorization_changed(int(manager.authorizationStatus()))

            def run_(self, box):
                box.call()

        _delegate_class = ZeitspurLocationDelegate
    return _delegate_class


class _Call:
    def __init__(self, fn) -> None:
        self.fn = fn

    def call(self) -> None:
        try:
            self.fn()
        except Exception:
            log.exception("Ortung: Aufruf fehlgeschlagen")


class LocationService:
    """Ein CLLocationManager auf eigenem Thread. Eine Instanz je Prozess (SERVICE)."""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._ns_thread = None
        self._manager = None
        self._delegate = None
        self._ready = threading.Event()
        self._fix: Fix | None = None
        self._updating = False
        self._state_lock = threading.Lock()

    # -- Thread mit Run-Loop
    def _start(self) -> bool:
        if not has_usage_description():
            return False
        with self._state_lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="location", daemon=True)
                self._thread.start()
        return self._ready.wait(5)

    def _run(self) -> None:
        from Foundation import NSDate, NSDefaultRunLoopMode, NSMachPort, NSRunLoop, NSThread

        cl = _corelocation()
        manager = cl["CLLocationManager"].alloc().init()
        delegate = _delegate().alloc().init()
        delegate.service = self
        manager.setDelegate_(delegate)
        manager.setDesiredAccuracy_(ACCURACY_M)
        manager.setDistanceFilter_(DISTANCE_FILTER_M)
        self._manager, self._delegate, self._ns_thread = manager, delegate, NSThread.currentThread()
        loop = NSRunLoop.currentRunLoop()
        loop.addPort_forMode_(NSMachPort.port(), NSDefaultRunLoopMode)   # hält die Run-Loop am Leben, ohne Takt
        self._ready.set()
        while True:
            loop.runMode_beforeDate_(NSDefaultRunLoopMode, NSDate.distantFuture())

    def _on_thread(self, fn) -> None:
        """fn auf dem Thread des CLLocationManager ausführen (dort muss er bedient werden)."""
        self._delegate.performSelector_onThread_withObject_waitUntilDone_(b"run:", self._ns_thread, _Call(fn), False)

    # -- Meldungen (auf dem Ortungs-Thread)
    def _received(self, loc) -> None:
        lat, lon = loc.coordinate()
        acc = float(loc.horizontalAccuracy())
        self._fix = Fix(int(loc.timestamp().timeIntervalSince1970() * 1000), float(lat), float(lon),
                        acc if acc >= 0 else None)

    def _authorization_changed(self, status: int) -> None:
        log.info("Ortung: Freigabe %s", status)
        if status in (AUTHORIZED_ALWAYS, AUTHORIZED_WHEN_IN_USE) and self._updating:
            self._manager.startUpdatingLocation()

    # -- für die Plugins
    def status(self) -> int | None:
        """Freigabe (CLAuthorizationStatus) - None, wenn dieses Programm gar nicht fragen darf."""
        if not has_usage_description():
            return None
        if self._manager is not None:
            return int(self._manager.authorizationStatus())
        # Ohne laufenden Dienst: die Klassenmethode - kostet keinen eigenen CLLocationManager (läuft oft, etwa beim
        # Öffnen des Plugin-Fensters)
        return int(_corelocation()["CLLocationManager"].authorizationStatus())

    def request_authorization(self) -> None:
        """Beim ersten Mal die Rückfrage von macOS zeigen (danach entscheidet die Systemeinstellung)."""
        if self.status() == NOT_DETERMINED and self._start():
            self._on_thread(lambda: self._manager.requestWhenInUseAuthorization())

    def start_updates(self) -> None:
        if not self._start():
            return
        self._updating = True
        self._on_thread(self._begin)

    def _begin(self) -> None:
        status = int(self._manager.authorizationStatus())
        if status == NOT_DETERMINED:
            self._manager.requestWhenInUseAuthorization()   # startet nach der Zustimmung (_authorization_changed)
        elif status in (AUTHORIZED_ALWAYS, AUTHORIZED_WHEN_IN_USE):
            self._manager.startUpdatingLocation()

    def stop_updates(self) -> None:
        self._updating = False
        self._fix = None
        if self._manager is not None:
            self._on_thread(lambda: self._manager.stopUpdatingLocation())

    def latest(self) -> Fix | None:
        return self._fix


SERVICE = LocationService()


def access_reason(service: LocationService | None = None) -> str | None:
    """Warum Zeitspur den Standort (und den WLAN-Namen) nicht bekommt - None, wenn es geht oder noch fragen kann."""
    service = service or SERVICE
    status = service.status()
    if status is None:
        return "Den Standort kann nur die installierte Zeitspur-App lesen."
    if status == DENIED:
        if not _corelocation()["CLLocationManager"].locationServicesEnabled():
            return "Die Ortungsdienste von macOS sind ausgeschaltet. " + SETTINGS_HINT
        return "Kein Zugriff auf den Standort. " + SETTINGS_HINT
    if status == RESTRICTED:
        return "Der Zugriff auf den Standort ist auf diesem Mac gesperrt (Bildschirmzeit oder Verwaltung)."
    return None


class Sampler:
    """Wie windows_location.Sampler: hält die Ortung am Laufen und liefert die letzte Position."""

    def __init__(self, service: LocationService | None = None) -> None:
        self.service = service or SERVICE
        self._closed = False
        self._started = False

    def read(self) -> Fix | None:
        if self._closed:
            return None
        if not self._started:
            self._started = True
            self.service.start_updates()
        return self.service.latest()

    def wait_for_fix(self, timeout_s: float = 10.0) -> Fix | None:
        deadline = time.monotonic() + timeout_s
        while True:
            fix = self.read()
            if fix is not None or time.monotonic() >= deadline:
                return fix
            time.sleep(0.25)

    def restart(self) -> None:
        """Nach dem Aufwachen: alte Position vergessen und neu orten."""
        if self._started:
            self.service.stop_updates()
            self._started = False

    def close(self) -> None:
        self.restart()
        self._closed = True


def describe_fix(fix: Fix | None) -> str:
    from .windows_location import MAX_ACCURACY_M

    if fix is None:
        return "macOS liefert gerade keinen Standort – ist WLAN eingeschaltet? Die erste Ortung dauert etwas."
    acc = f" (Genauigkeit ±{fix.acc:.0f} m)" if fix.acc is not None else ""
    if fix.acc is not None and fix.acc > MAX_ACCURACY_M:
        return f"macOS liefert nur einen ungenauen Standort{acc} – zu grob für Orte, solche Messungen werden verworfen."
    return f"Bereit – macOS liefert einen Standort{acc}."
