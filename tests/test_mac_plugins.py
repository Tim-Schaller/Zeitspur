"""Plugins am Mac: Windows-Plugins sind ausgeblendet, die übrigen laufen - Zugangsdaten im Schlüsselbund."""
import sys

import pytest

from zeitspur import credentials, mackeychain, plugins
from zeitspur.config import Config

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Mac-Plugins")

MAC_PLUGINS = {"teams", "ics", "git", "github", "langdock", "dawarich", "mac_calendar", "mac_mail"}
# Windows-Ids, die am Mac ein eigenes Gegenstück haben (macplugins.py)
MAC_COUNTERPARTS = {"pc_times", "browser_history", "calls_local", "teams_local", "wifi", "windows_location",
                    "notifications", "outlook_mail"}
REAL_WINDOWS_ONLY = frozenset({"outlook", "outlook_mail", "teams_local", "calls_local", "notifications",
                               "browser_history", "pc_times", "wifi", "windows_location"})


@pytest.fixture(autouse=True)
def mac_filter(monkeypatch):
    monkeypatch.setattr(plugins, "WINDOWS_ONLY", REAL_WINDOWS_ONLY)


def test_angeboten_werden_nur_mac_taugliche_plugins():
    offered = {p.id for p in plugins.offered()}
    assert offered == (MAC_PLUGINS | MAC_COUNTERPARTS) & {p.id for p in plugins.PLUGINS}
    assert offered & REAL_WINDOWS_ONLY == MAC_COUNTERPARTS


def test_plugin_ids_am_mac_sind_stabil():
    """Wie test_plugins.test_plugin_ids_sind_stabil: dieselben Ids wie unter Windows, dazu der Mac-Kalender."""
    assert [p.id for p in plugins.PLUGINS] == [
        "outlook", "mac_calendar", "teams", "teams_local", "ics", "outlook_mail", "mac_mail", "calls_local",
        "notifications",
        "browser_history", "git", "github", "pc_times", "wifi", "langdock", "dawarich", "windows_location"]


def test_gegenstuecke_ersetzen_die_windows_plugins_an_ihrer_stelle():
    """Dieselbe Id, dieselbe Zeile im Zeitstrahl - aber die Mac-Klasse, nie die Windows-Klasse."""
    from zeitspur import macplugins

    for pid in MAC_COUNTERPARTS:
        p = plugins.get(pid)
        assert isinstance(p, macplugins.COUNTERPARTS[pid]) and p.mac
        assert p.lane == plugins.display(pid)["lane"]
    assert [p.id for p in plugins.PLUGINS] == [p.id for p in plugins._registry(True)]


def test_windows_plugins_in_der_konfiguration_werden_ignoriert():
    cfg = Config(installed_plugins=["outlook", "ics", "git", "pc_times"])
    assert [p.id for p in plugins.installed(cfg)] == ["ics", "git", "pc_times"]


def test_angebotene_plugins_lassen_sich_beschreiben_ohne_windows_module():
    """describe() und unavailable_reason() dürfen am Mac nichts aus Windows (winreg, win32com ...) laden."""
    cfg = Config()
    for p in plugins.offered():
        info = p.describe(cfg)
        assert info["id"] == p.id
        p.unavailable_reason()
    assert "winreg" not in sys.modules and "win32com" not in sys.modules


def test_windows_plugin_hinzufuegen_wird_abgelehnt(data_dir):
    from zeitspur.app import App

    app = App.__new__(App)
    app.cfg = Config()
    with pytest.raises(ValueError, match="gibt es auf diesem Rechner nicht"):
        App.add_plugin(app, "outlook")
    assert app.cfg.installed_plugins == []


def test_ersteinrichtung_nimmt_keine_windows_plugins(monkeypatch):
    from zeitspur.timeline_ui.bridge import Bridge

    captured = {}

    class FakeApp:
        def complete_first_run(self, cfg):
            captured["plugins"] = list(cfg.installed_plugins)
            return True

    bridge = Bridge.__new__(Bridge)
    bridge._app = FakeApp()
    monkeypatch.setattr(Bridge, "get_state", lambda self: {})
    bridge.complete_setup({"installed_plugins": ["outlook", "ics", "git"]})
    assert captured["plugins"] == ["ics", "git"]


def test_zugangsdaten_von_teams_und_dawarich_liegen_im_schluesselbund(data_dir):
    from zeitspur import dawarich, teams

    p = teams.save_credentials("tenant-0000", "client-0000", "geheimnis-0000")
    raw = p.read_bytes()
    assert raw.startswith(mackeychain.BLOB_MAGIC) and b"geheimnis-0000" not in raw
    assert teams.load_credentials()["client_secret"] == "geheimnis-0000"
    p = dawarich.save_credentials("https://dawarich.example.com", "token-0000")
    assert p.read_bytes().startswith(mackeychain.BLOB_MAGIC) and b"token-0000" not in p.read_bytes()
    assert dawarich.load_credentials()["token"] == "token-0000"
    credentials.save("ics", {"urls": "https://kalender.example.com/privat.ics"})
    assert b"kalender" not in credentials.path("ics").read_bytes()
    assert credentials.load("ics") == {"urls": "https://kalender.example.com/privat.ics"}


def test_https_prueft_mit_dem_zertifikatsspeicher_von_macos():
    """Wie unter Windows (truststore): Kette und Hostname werden geprüft, hier über die Mac-Systemprüfung."""
    import ssl

    import truststore

    from zeitspur import winutil

    ctx = winutil.https_context()
    assert isinstance(ctx, truststore.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    assert "truststore._macos" in sys.modules
