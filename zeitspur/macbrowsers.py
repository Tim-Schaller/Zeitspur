"""Private Browserfenster am Mac erkennen.

Unter Windows tragen private Browserfenster ihre Kennung im Titel ("[InPrivate]", "(Inkognito)") - darauf passen die
Ausschlussregeln (config.DEFAULT_EXCLUDED_TITLES). Am Mac zeigt der Titel nur die Seite: Ein InPrivate-Fenster mit
geladener Seite sah fuer Zeitspur aus wie jedes andere und wurde aufgenommen (am 17.12.2026 nachgestellt).

Chromium-Browser (Edge, Chrome, Brave, Vivaldi, Chromium) verraten ueber AppleScript, ob ein Fenster privat ist
("mode": normal/incognito). Zeitspur fragt das je neuem Fenster einmal ab - nicht in jedem Takt, das kostet kaum
Energie - und kennzeichnet private Fenster im Titel wie unter Windows, sodass dieselben Regeln greifen.
Solange ein neues Browserfenster noch nicht geprueft ist, gilt es vorsichtshalber als privat (wird geschwaerzt).
macOS fragt beim ersten Mal je Browser "Zeitspur moechte <Browser> steuern". Wird das abgelehnt, erkennt Zeitspur
private Fenster dieses Browsers nicht und schreibt das einmal ins Protokoll.
Safari und Firefox geben diese Auskunft nicht.
"""
from __future__ import annotations

import logging
import subprocess
import threading
import time

log = logging.getLogger(__name__)

# Bundle-Kennung -> Kennzeichnung im Titel (wie die Browser es unter Windows tun)
CHROMIUM_BROWSERS = {
    "com.microsoft.edgemac": "[InPrivate]",
    "com.microsoft.edgemac.Beta": "[InPrivate]",
    "com.microsoft.edgemac.Dev": "[InPrivate]",
    "com.google.Chrome": "(Inkognito)",
    "com.google.Chrome.beta": "(Inkognito)",
    "com.brave.Browser": "(Inkognito)",
    "com.vivaldi.Vivaldi": "(Inkognito)",
    "org.chromium.Chromium": "(Inkognito)",
}
QUERY_TIMEOUT_S = 120.0          # lang genug fuer die Rueckfrage von macOS beim ersten Mal
BOUNDS_TOLERANCE = 3             # Punkte: AppleScript und Fensterliste runden unterschiedlich
ERR_NOT_PERMITTED = "-1743"      # errAEEventNotPermitted: Steuerung des Browsers nicht erlaubt
RETRY_AFTER_S = 60.0             # nach einer gescheiterten Abfrage erst dann wieder fragen

_SCRIPT = '''set res to ""
tell application id "%s"
  repeat with w in windows
    set b to bounds of w
    set res to res & (mode of w) & ";" & (item 1 of b) & ";" & (item 2 of b) & ";" & (item 3 of b) & ";" & (item 4 of b) & linefeed
  end repeat
end tell
return res'''


def parse_answer(text: str) -> list[tuple[bool, tuple[int, int, int, int]]]:
    """Ausgabe des Skripts -> [(privat?, (links, oben, rechts, unten))]."""
    result = []
    for line in (text or "").splitlines():
        parts = line.strip().split(";")
        if len(parts) != 5:
            continue
        try:
            rect = tuple(int(round(float(p.replace(",", ".")))) for p in parts[1:])
        except ValueError:
            continue
        result.append((parts[0].strip().lower() == "incognito", rect))   # type: ignore[arg-type]
    return result


def match_private(windows: list[dict], answer: list[tuple[bool, tuple]]) -> dict[int, bool]:
    """Ordnet die Antwort des Browsers seinen Fenstern zu (ueber die Lage). Passt ein privates Fenster auf mehrere,
    gelten alle als privat; ein Fenster ohne passende Antwort gilt vorsichtshalber ebenfalls als privat."""
    out: dict[int, bool] = {}
    for w in windows:
        hits = [private for private, rect in answer
                if all(abs(a - b) <= BOUNDS_TOLERANCE for a, b in zip(rect, w["rect"]))]
        out[w["id"]] = any(hits) if hits else True
    return out


class PrivateWindowDetector:
    """Merkt sich je Fensternummer, ob es privat ist; fragt nur bei neuen Fenstern nach (im Hintergrund)."""

    def __init__(self, run=None):
        self._run = run or _osascript
        self._lock = threading.Lock()
        self._known: dict[int, bool] = {}
        self._pending: set[str] = set()      # Browser, deren Abfrage gerade laeuft
        self._denied: set[str] = set()       # Browser, deren Steuerung macOS nicht erlaubt
        self._failed_at: dict[str, float] = {}

    def marker_for(self, bundle_id: str | None) -> str | None:
        return CHROMIUM_BROWSERS.get(bundle_id or "")

    def private_ids(self, windows: list[dict], bundle_of) -> set[int]:
        """Nummern der privaten (oder noch ungeprueften) Fenster. `windows`: Eintraege aus macutil.window_list()
        (gewoehnliche Fenster, Ebene 0); `bundle_of(pid)` liefert die Bundle-Kennung."""
        by_browser: dict[str, list[dict]] = {}
        for w in windows:
            bundle = bundle_of(w["pid"])
            if bundle in CHROMIUM_BROWSERS:
                by_browser.setdefault(bundle, []).append(w)
        result: set[int] = set()
        with self._lock:
            present = {w["id"] for ws in by_browser.values() for w in ws}
            for wid in [k for k in self._known if k not in present]:
                del self._known[wid]           # geschlossene Fenster vergessen
            for bundle, ws in by_browser.items():
                unknown = [w for w in ws if w["id"] not in self._known]
                retry_ok = time.monotonic() - self._failed_at.get(bundle, -RETRY_AFTER_S) >= RETRY_AFTER_S
                if unknown and bundle not in self._denied and bundle not in self._pending and retry_ok:
                    self._pending.add(bundle)
                    threading.Thread(target=self._classify, args=(bundle, ws), name="privat-pruefen",
                                     daemon=True).start()
                for w in ws:
                    if bundle in self._denied:
                        continue
                    if self._known.get(w["id"], True):   # unbekannt = vorsichtshalber privat
                        result.add(w["id"])
        return result

    def _classify(self, bundle: str, windows: list[dict]) -> None:
        try:
            ok, text = self._run(_SCRIPT % bundle)
            with self._lock:
                if ok:
                    self._known.update(match_private(windows, parse_answer(text)))
                    self._failed_at.pop(bundle, None)
                elif ERR_NOT_PERMITTED in text:
                    self._denied.add(bundle)
                    log.warning("macOS erlaubt Zeitspur nicht, %s zu fragen - private Fenster dieses Browsers werden "
                                "nicht erkannt (Systemeinstellungen → Datenschutz & Sicherheit → Automation)", bundle)
                else:
                    self._failed_at[bundle] = time.monotonic()
                    log.debug("Private Fenster von %s nicht abfragbar", bundle)
        finally:
            with self._lock:
                self._pending.discard(bundle)


def _osascript(script: str) -> tuple[bool, str]:
    try:
        r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True,
                           timeout=QUERY_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr)
