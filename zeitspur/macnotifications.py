"""Mitteilungen am Mac: was die Mitteilungszentrale von macOS anzeigt - von Teams, Outlook, Slack, WhatsApp,
Nachrichten und jeder anderen App. Gegenstück zu notifications.py (dort die Datenbank von Windows); Zeilen und
Einstellungen kommen von dort.

Gelesen wird die Datenbank der Mitteilungszentrale - nur lesend, direkt aus der Datei:
    ~/Library/Group Containers/group.com.apple.usernoted/db2/db
    record (rec_id, app_id, data = Binär-Plist mit req.titl/subt/body, delivered_date = Sekunden seit 2001)
    app    (app_id, identifier = Bundle-Id)
macOS schützt sie: lesbar erst mit Festplattenvollzugriff für Zeitspur. Ohne ihn verweigert macOS das Öffnen; das
Plugin meldet das, statt still nichts zu liefern. Die Datenbank wird nur vom Mitschreiber eines hinzugefügten
Plugins angefasst, nie schon beim Öffnen des Plugin-Fensters (sonst könnte macOS nachfragen).

macOS hält Mitteilungen nur eine Weile vor; deshalb schaut Zeitspur regelmäßig nach (nur, wenn sich die Datei
geändert hat) und schreibt neue selbst mit. Rückwirkend gibt es nur, was noch vorgehalten wird. Solange die Aufnahme
pausiert, wird nichts gelesen.
"""
from __future__ import annotations

import logging
import plistlib
import sqlite3
from datetime import datetime
from pathlib import Path

from . import notifications
from .notifications import Toast

log = logging.getLogger(__name__)

SOURCE = "notifications"           # dieselbe Quelle wie unter Windows: Zeitstrahl-Zeile "Mitteilungen"
EPOCH_2001_S = 978_307_200
FDA_HINT = ("Festplattenvollzugriff für Zeitspur einschalten (Systemeinstellungen › Datenschutz & Sicherheit › "
            "Festplattenvollzugriff)")
# Apple-Apps, deren Mitteilungen von Menschen kommen - alle übrigen com.apple.* gelten als Systemmeldungen
APPLE_APPS = {"com.apple.mail": "Mail", "com.apple.mobilesms": "Nachrichten", "com.apple.ical": "Kalender",
              "com.apple.facetime": "FaceTime", "com.apple.reminders": "Erinnerungen", "com.apple.notes": "Notizen",
              "com.apple.iphonesimulator": None}
KNOWN = {"com.microsoft.teams2": "Teams", "com.microsoft.teams": "Teams", "com.microsoft.outlook": "Outlook",
         "com.tinyspeck.slackmacgap": "Slack", "net.whatsapp.whatsapp": "WhatsApp", "desktop.whatsapp": "WhatsApp",
         "org.whispersystems.signal-desktop": "Signal", "ru.keepcoder.telegram": "Telegram",
         "com.hnc.discord": "Discord", "us.zoom.xos": "Zoom", "com.anthropic.claudefordesktop": "Claude"}


def db_path() -> Path:
    return Path.home() / "Library" / "Group Containers" / "group.com.apple.usernoted" / "db2" / "db"


class NotificationsBlocked(Exception):
    """macOS verweigert das Lesen (Festplattenvollzugriff fehlt) - oder es gibt die Datenbank nicht."""


MISSING = "Die Mitteilungszentrale hat auf diesem Mac noch keine Datenbank angelegt"


_names: dict[str, str] = {}


def _bundle_name(bundle: str) -> str:
    if bundle not in _names:
        name = None
        try:
            from AppKit import NSWorkspace
            url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(bundle)
            if url is not None:
                name = Path(str(url.path())).stem
        except Exception:
            pass
        _names[bundle] = name or bundle.rsplit(".", 1)[-1] or bundle
    return _names[bundle]


def app_name(bundle: str) -> tuple[str, bool]:
    """Bundle-Id -> (Anzeigename, Systemmeldung?)."""
    b = (bundle or "").lower()
    if b in KNOWN:
        return KNOWN[b], False
    if b in APPLE_APPS:
        return APPLE_APPS[b] or "Simulator", APPLE_APPS[b] is None
    if b.startswith("com.apple."):
        return _bundle_name(bundle), True
    return _bundle_name(bundle), False


def parse_record(data: bytes | None) -> tuple[str, ...]:
    """Binär-Plist eines Eintrags -> sichtbare Texte (Titel, Untertitel, Text)."""
    if not data:
        return ()
    try:
        obj = plistlib.loads(bytes(data))
    except Exception:
        return ()
    req = obj.get("req") if isinstance(obj, dict) else None
    if not isinstance(req, dict):
        return ()
    texts = []
    for key in ("titl", "subt", "body"):
        value = req.get(key)
        if isinstance(value, str) and " ".join(value.split()):
            texts.append(" ".join(value.split()))
    return tuple(texts)


def read_records(path: Path | None = None, after_id: int = 0) -> list[tuple[Toast, int]]:
    """(Mitteilung, rec_id) aller Einträge mit rec_id > after_id, älteste zuerst."""
    p = path or db_path()
    try:
        p.stat()                   # fehlt sie, oder sperrt macOS? (SQLite meldet beides gleich)
    except FileNotFoundError as e:
        raise NotificationsBlocked(MISSING) from e
    except PermissionError as e:
        raise NotificationsBlocked(FDA_HINT) from e
    try:
        con = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            rows = con.execute(
                "SELECT r.rec_id, r.delivered_date, a.identifier, r.data FROM record r "
                "JOIN app a ON a.app_id = r.app_id WHERE r.rec_id > ? ORDER BY r.rec_id", (after_id,)).fetchall()
        finally:
            con.close()
    except PermissionError as e:
        raise NotificationsBlocked(FDA_HINT) from e
    except sqlite3.OperationalError as e:
        if "unable to open" in str(e).lower() or "authorization" in str(e).lower():
            raise NotificationsBlocked(FDA_HINT) from e
        raise
    out = []
    for rec_id, delivered, bundle, data in rows:
        if delivered is None:
            continue
        ts = int(round((float(delivered) + EPOCH_2001_S) * 1000))
        out.append((Toast(int(rec_id), ts, str(bundle or ""), parse_record(data)), int(rec_id)))
    return out


def _stamp(path: Path) -> tuple | None:
    """Ändert sich, sobald macOS in die Datenbank schreibt (Hauptdatei oder Journal)."""
    out = []
    for p in (path, path.with_name(path.name + "-wal")):
        try:
            st = p.stat()
            out.append((st.st_size, st.st_mtime_ns))
        except OSError:
            out.append(None)
    return tuple(out)


class NotificationRecorder:
    """Wie notifications.NotificationRecorder: schreibt neue Mitteilungen einmalig mit."""

    def __init__(self, read=read_records, path: Path | None = None) -> None:
        self._read = read
        self._path = path
        self._last_poll = -notifications.POLL_MS
        self._last_stamp = None
        self._max_id = 0
        self.blocked: str | None = None

    def observe(self, storage, now_ms: int, settings: dict, *, titles_allowed: bool = True) -> int:
        if not titles_allowed:
            return 0          # Aufnahme pausiert: keine Inhalte lesen
        if now_ms - self._last_poll < notifications.POLL_MS:
            return 0
        self._last_poll = now_ms
        stamp = _stamp(self._path or db_path())
        if stamp is not None and stamp == self._last_stamp and not self.blocked:
            return 0          # nichts Neues geschrieben
        try:
            records = self._read(self._path, self._max_id) if self._path else self._read(after_id=self._max_id)
        except NotificationsBlocked as e:
            if self.blocked is None:
                log.warning("Mitteilungen nicht lesbar: %s", e)
            self.blocked = str(e)
            return 0
        self.blocked = None
        self._last_stamp = stamp
        ignore = {a.strip().lower() for a in settings.get("ignore_apps") or [] if a.strip()}
        only = {a.strip().lower() for a in settings.get("only_apps") or [] if a.strip()}
        written = 0
        for toast, rec_id in records:
            self._max_id = max(self._max_id, rec_id)
            name, system = app_name(toast.app_id)
            if system and settings.get("ignore_system", True):
                continue
            if name.lower() in ignore or (only and name.lower() not in only):
                continue
            row = notifications.build_row(toast, name, store_text=bool(settings.get("store_text", True)))
            row["ext_id"] = f"un-{toast.id}-{toast.arrival_ms}"
            if storage.event_by_ext_id(SOURCE, row["ext_id"], toast.arrival_ms):
                continue
            storage.upsert_event(SOURCE, row)
            written += 1
        return written


def describe_current(read=read_records) -> str:
    """Für "Verbindung testen": wie viele Mitteilungen macOS gerade vorhält, von welchen Apps."""
    try:
        records = read()
    except NotificationsBlocked as e:
        return f"Nicht lesbar: {e}."
    except sqlite3.Error as e:
        return f"Mitteilungen nicht lesbar: {e}"
    if not records:
        return "Bereit. macOS hält gerade keine Mitteilungen vor – neue werden ab jetzt erfasst."
    apps = sorted({app_name(t.app_id)[0] for t, _ in records if not app_name(t.app_id)[1]})
    newest = datetime.fromtimestamp(max(t.arrival_ms for t, _ in records) / 1000).strftime("%d.%m. %H:%M")
    return (f"Bereit. macOS hält {len(records)} Mitteilungen vor (neueste {newest})"
            + (" von: " + ", ".join(apps[:8]) if apps else "") + ".")
