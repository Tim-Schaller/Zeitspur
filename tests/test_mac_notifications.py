"""Mitteilungen am Mac: Datenbank der Mitteilungszentrale -> Zeilen; Sperre durch macOS (erfundene Daten)."""
import json
import plistlib
import sqlite3
import sys

import pytest

from zeitspur import macnotifications as mn, plugins
from zeitspur.config import Config

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Mitteilungszentrale von macOS")

T = 1_790_000_000_000


def _db(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE IF NOT EXISTS app (app_id INTEGER PRIMARY KEY, identifier TEXT);"
                      "CREATE TABLE IF NOT EXISTS record (rec_id INTEGER PRIMARY KEY, app_id INTEGER, data BLOB,"
                      " delivered_date REAL);")
    for rec_id, bundle, ts_ms, req in records:
        con.execute("INSERT OR IGNORE INTO app (identifier) VALUES (?)", (bundle,))
        app_id = con.execute("SELECT app_id FROM app WHERE identifier = ?", (bundle,)).fetchone()[0]
        data = plistlib.dumps({"app": bundle, "req": req}, fmt=plistlib.FMT_BINARY)
        con.execute("INSERT INTO record VALUES (?, ?, ?, ?)", (rec_id, app_id, data, ts_ms / 1000 - mn.EPOCH_2001_S))
    con.commit()
    con.close()


SETTINGS = {"store_text": True, "ignore_system": True, "ignore_apps": [], "only_apps": []}


def _rows(storage):
    return sorted((e for e in storage.events_between(T - 1, T + 10 ** 8) if e["source"] == "notifications"),
                  key=lambda e: e["ts_start"])


def test_mitteilungen_werden_einmalig_mitgeschrieben(tmp_path, storage):
    db = tmp_path / "db2" / "db"
    _db(db, [
        (1, "com.microsoft.teams2", T, {"titl": "Max Mustermann", "body": "Hast du kurz Zeit?"}),
        (2, "com.apple.mobilesms", T + 1000, {"titl": "Erika", "subt": "", "body": "Bin gleich da"}),
        (3, "com.apple.softwareupdate", T + 2000, {"titl": "Updates verfügbar"}),          # Systemmeldung
        (4, "com.example.superapp", T + 3000, {"titl": "Neue Aufgabe", "subt": "Projekt", "body": "Bitte ansehen"}),
    ])
    rec = mn.NotificationRecorder(path=db)
    assert rec.observe(storage, T + 5000, SETTINGS) == 3
    rows = _rows(storage)
    assert [r["subject"] for r in rows] == ["Teams: Max Mustermann", "Nachrichten: Erika", "superapp: Neue Aufgabe"]
    assert json.loads(rows[0]["extra"]) == {"app": "Teams", "text": "Hast du kurz Zeit?"}
    assert json.loads(rows[2]["extra"])["text"] == "Projekt · Bitte ansehen"
    assert all(r["category"] == "notification" for r in rows)
    assert rec.observe(storage, T + 40_000, SETTINGS) == 0                 # nichts Neues
    _db(db, [(5, "com.microsoft.teams2", T + 50_000, {"titl": "Anna", "body": "Danke!"})])
    assert rec.observe(storage, T + 80_000, SETTINGS) == 1
    fresh = mn.NotificationRecorder(path=db)                              # nach einem Neustart: keine Doppelten
    assert fresh.observe(storage, T + 90_000, SETTINGS) == 0


def test_einstellungen_textvorschau_und_apps(tmp_path, storage):
    db = tmp_path / "db2" / "db"
    _db(db, [(1, "com.microsoft.teams2", T, {"titl": "Max", "body": "Geheim"}),
             (2, "com.tinyspeck.slackmacgap", T + 1000, {"titl": "#allgemein"})])
    mn.NotificationRecorder(path=db).observe(storage, T + 5000, {**SETTINGS, "store_text": False,
                                                                 "ignore_apps": ["Slack"]})
    rows = _rows(storage)
    assert [r["subject"] for r in rows] == ["Teams: Max"] and "text" not in json.loads(rows[0]["extra"])


def test_pausierte_aufnahme_liest_nichts(tmp_path, storage):
    db = tmp_path / "db2" / "db"
    _db(db, [(1, "com.microsoft.teams2", T, {"titl": "Max"})])
    assert mn.NotificationRecorder(path=db).observe(storage, T, SETTINGS, titles_allowed=False) == 0


def test_sperre_durch_macos_wird_gemeldet_und_weiter_versucht(storage, monkeypatch):
    attempts = []

    def blocked(*args, **kwargs):
        attempts.append(1)
        raise mn.NotificationsBlocked(mn.FDA_HINT)

    rec = mn.NotificationRecorder(read=blocked)
    plugin = plugins.get("notifications")
    monkeypatch.setattr(plugin, "_recorder", rec)
    assert rec.observe(storage, T, SETTINGS) == 0 and "Festplattenvollzugriff" in rec.blocked
    cfg = Config(installed_plugins=["notifications"])
    assert plugin.unavailable_reason() is None                           # Beobachter läuft weiter ...
    assert "Festplattenvollzugriff" in plugin.describe(cfg)["problem"]   # ... und das Menü zeigt das Problem
    rec.observe(storage, T + 60_000, SETTINGS)
    assert len(attempts) == 2
    rec._read = lambda *a, **k: []
    rec.observe(storage, T + 120_000, SETTINGS)
    assert rec.blocked is None and plugin.describe(cfg)["problem"] is None


def test_ohne_festplattenvollzugriff_kommt_eine_klare_meldung(tmp_path, monkeypatch):
    db = tmp_path / "db"
    with pytest.raises(mn.NotificationsBlocked, match="noch keine Datenbank"):   # fehlt: keine Sperre
        mn.read_records(db)
    db.write_bytes(b"")

    def deny(*args, **kwargs):
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(mn.sqlite3, "connect", deny)
    with pytest.raises(mn.NotificationsBlocked, match="Festplattenvollzugriff"):
        mn.read_records(db)
    assert "Festplattenvollzugriff" in mn.describe_current(lambda: mn.read_records(db))


def test_browser_sperre_gilt_eine_weile_dann_neuer_versuch(monkeypatch):
    from zeitspur import macbrowserhistory as mb, timeutil

    p = plugins.get("browser_history")
    monkeypatch.setattr(p, "_blocked", None)
    now = [T]
    monkeypatch.setattr(timeutil, "now_ms", lambda: now[0])

    def blocked(*args, **kwargs):
        raise mb.BrowsersBlocked("Gesperrt von macOS: Edge – " + mb.FDA_HINT)

    monkeypatch.setattr(mb, "fetch_phases", blocked)
    ctx = plugins.SyncContext(Config(), None, T, T + 1)
    with pytest.raises(mb.BrowsersBlocked):
        p.fetch(ctx, None, None)
    assert "Festplattenvollzugriff" in p.not_ready_reason(Config())
    now[0] = T + p.BLOCKED_RETRY_MS + 1
    assert p.not_ready_reason(Config()) is None
