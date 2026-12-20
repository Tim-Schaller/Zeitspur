"""Browser-Verlauf am Mac: Ordner der Browser, Safari (ohne iCloud-Besuche), Sperren durch macOS (erfundene Daten)."""
import sqlite3
import sys

import pytest

from zeitspur import browser_history, macbrowserhistory as mb, plugins

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Browser-Ordner am Mac")

MIN = 60_000
T = 1_790_000_000_000


def _safari_db(path, visits):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE history_items (id INTEGER PRIMARY KEY, url TEXT);"
                      "CREATE TABLE history_visits (id INTEGER PRIMARY KEY, history_item INTEGER, visit_time REAL,"
                      " title TEXT, load_successful BOOLEAN DEFAULT 1, redirect_destination INTEGER,"
                      " origin INTEGER DEFAULT 0);")
    for i, (ts_ms, url, title, origin, ok, redirect) in enumerate(visits, start=1):
        con.execute("INSERT INTO history_items VALUES (?, ?)", (i, url))
        con.execute("INSERT INTO history_visits (history_item, visit_time, title, load_successful, "
                    "redirect_destination, origin) VALUES (?, ?, ?, ?, ?, ?)",
                    (i, ts_ms / 1000 - mb.SAFARI_EPOCH_S, title, ok, redirect, origin))
    con.commit()
    con.close()


def _chromium_db(path, visits):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT);"
                      "CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER, transition INTEGER);")
    for i, (ts_ms, url, title) in enumerate(visits, start=1):
        con.execute("INSERT INTO urls VALUES (?, ?, ?)", (i, url, title))
        con.execute("INSERT INTO visits (url, visit_time, transition) VALUES (?, ?, ?)",
                    (i, ts_ms * 1000 + browser_history.CHROMIUM_OFFSET_US, 0x30000001))
    con.commit()
    con.close()


def _firefox_db(path, visits):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT);"
                      "CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER,"
                      " visit_type INTEGER);")
    for i, (ts_ms, url, title) in enumerate(visits, start=1):
        con.execute("INSERT INTO moz_places VALUES (?, ?, ?)", (i, url, title))
        con.execute("INSERT INTO moz_historyvisits (place_id, visit_date, visit_type) VALUES (?, ?, 1)",
                    (i, ts_ms * 1000))
    con.commit()
    con.close()


@pytest.fixture
def browsers(tmp_path):
    support = tmp_path / "Application Support"
    safari = tmp_path / "Safari" / "History.db"
    _safari_db(safari, [
        (T, "https://www.beispiel.de/a", "Beispiel A", 0, 1, None),
        (T + MIN * 2, "https://handy.example.com/", "Vom iPhone", 1, 1, None),        # iCloud: übersprungen
        (T + MIN * 3, "https://weiter.example.com/", "Zwischenstation", 0, 1, 7),   # Weiterleitung
        (T + MIN * 4, "https://kaputt.example.com/", "Fehler", 0, 0, None),         # nicht geladen
    ])
    _chromium_db(support / "Microsoft Edge" / "Default" / "History", [(T + MIN, "https://docs.example.org/x", "Doku")])
    _chromium_db(support / "Microsoft Edge" / "Profile 1" / "History", [])
    (support / "Microsoft Edge" / "System Profile").mkdir()
    _chromium_db(support / "com.operasoftware.Opera" / "History", [])
    _firefox_db(support / "Firefox" / "Profiles" / "abcd.default-release" / "places.sqlite",
                [(T + MIN * 5, "https://wiki.example.org/", "Wiki")])
    return support, safari


def test_profile_aller_browser_werden_gefunden(browsers):
    support, safari = browsers
    profiles, blocked = mb.scan(support, safari)
    assert [(p.browser, p.name, p.engine) for p in profiles] == [
        ("Safari", "Standard", "safari"), ("Edge", "Default", "chromium"), ("Edge", "Profile 1", "chromium"),
        ("Opera", "Standard", "chromium"), ("Firefox", "default-release", "firefox")]
    assert blocked == []
    assert mb.installed_browsers(support, safari) == ["Safari", "Edge", "Opera", "Firefox"]


def test_safari_ohne_icloud_weiterleitungen_und_fehlschlaege(browsers):
    support, safari = browsers
    visits = mb.read_visits(mb.Profile("Safari", "Standard", safari, "safari"), T - MIN, T + 10 * MIN)
    assert [(v.ts_ms, v.url, v.title, v.browser) for v in visits] == [
        (T, "https://www.beispiel.de/a", "Beispiel A", "Safari")]


def test_surf_phase_aus_allen_browsern(browsers):
    support, safari = browsers
    profiles, _ = mb.scan(support, safari)
    rows = mb.fetch_phases(T - MIN, T + 30 * MIN, exclude_domains=["wiki.example.org"], store_titles=True,
                           title_patterns=(), profiles=profiles)
    assert len(rows) == 1
    assert rows[0]["subject"] == "beispiel.de, docs.example.org" and rows[0]["category"] == "web"


def test_gesperrte_ordner_werden_benannt_statt_still_leer(monkeypatch, tmp_path):
    support = tmp_path / "Application Support"
    (support / "Microsoft Edge").mkdir(parents=True)
    safari = tmp_path / "Safari" / "History.db"
    safari.parent.mkdir()
    real_iterdir = type(support).iterdir

    def iterdir(self):
        if self.name == "Microsoft Edge":
            raise PermissionError(1, "Operation not permitted")
        return real_iterdir(self)

    monkeypatch.setattr(type(support), "iterdir", iterdir)
    profiles, blocked = mb.scan(support, safari)
    assert profiles == [] and blocked == ["Safari", "Edge"]
    monkeypatch.setattr(mb, "scan", lambda *a: (profiles, blocked))
    with pytest.raises(mb.BrowsersBlocked, match="Festplattenvollzugriff"):
        mb.fetch_phases(T, T + MIN, exclude_domains=[], store_titles=True, title_patterns=())
    assert "Gesperrt von macOS: Safari, Edge" in mb.describe_profiles()


def test_plugin_fenster_sieht_nicht_in_die_geschuetzten_ordner(monkeypatch):
    """unavailable_reason() läuft beim Öffnen des Plugin-Fensters - es darf keine macOS-Rückfrage auslösen."""
    monkeypatch.setattr(mb, "scan", lambda *a: pytest.fail("darf nicht hineinsehen"))
    monkeypatch.setattr(mb, "installed_browsers", lambda *a: ["Safari"])
    p = plugins.get("browser_history")
    assert p.mac and p.unavailable_reason() is None
    monkeypatch.setattr(mb, "installed_browsers", lambda *a: [])
    assert p.unavailable_reason() == "Kein unterstützter Browser gefunden."
