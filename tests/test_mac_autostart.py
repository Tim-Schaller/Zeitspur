"""Autostart am Mac (LaunchAgent). Jeder Test hat ein eigenes Home: ~/Library/LaunchAgents ist nie das echte."""
import plistlib
import sys
from pathlib import Path

import pytest

from zeitspur import autostart, macautostart

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="LaunchAgent nur am Mac")


def test_ein_und_ausschalten():
    assert autostart.available() and not autostart.is_enabled()
    assert autostart.set_enabled(True) is True
    p = macautostart.plist_path()
    assert p.parent == Path.home() / "Library" / "LaunchAgents" and "Zeitspur" in p.name
    data = plistlib.loads(p.read_bytes())
    assert data["Label"] == macautostart.LABEL and data["RunAtLoad"] is True and data["KeepAlive"] is False
    assert data["ProgramArguments"][-1] == "--autostart" and data["LimitLoadToSessionType"] == "Aqua"
    assert autostart.current_command() == autostart.target_command()
    assert autostart.set_enabled(False) is False and not p.exists()
    assert autostart.disable() is True                    # schon aus: trotzdem Erfolg


def test_quelltext_start_laesst_sich_ausfuehren():
    args = macautostart.program_arguments()
    assert args[1] == "-c" and "from zeitspur.service_main import run" in args[2]
    compile(args[2], "<autostart>", "exec")               # Pfad sicher als Literal eingesetzt


def test_app_paket_startet_sich_selbst(monkeypatch, tmp_path):
    exe = tmp_path / "Zeitspur.app" / "Contents" / "MacOS" / "Zeitspur"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys.executable", str(exe))
    assert macautostart.program_arguments() == [str(exe.resolve()), "--autostart"]


def test_veralteter_pfad_wird_nachgezogen(monkeypatch, tmp_path):
    p = macautostart.plist_path()
    p.parent.mkdir(parents=True)
    p.write_bytes(plistlib.dumps(macautostart.build_plist(["/Alt/Zeitspur.app/Contents/MacOS/Zeitspur", "--autostart"])))
    exe = tmp_path / "Neu" / "Zeitspur.app" / "Contents" / "MacOS" / "Zeitspur"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys.executable", str(exe))
    assert autostart.refresh_if_stale() is True
    assert plistlib.loads(p.read_bytes())["ProgramArguments"][0] == str(exe.resolve())
    assert autostart.refresh_if_stale() is False


def test_kaputte_datei_gilt_als_aus():
    p = macautostart.plist_path()
    p.parent.mkdir(parents=True)
    p.write_text("kein plist", encoding="utf-8")
    assert autostart.current_command() is None


def test_ersteinrichtung_schlaegt_autostart_vor(storage, key):
    """Am Mac legt kein Installationsprogramm den Autostart an: Die Ersteinrichtung belegt den Haken vor - sonst
    nimmt Zeitspur nach dem nächsten Neustart des Macs unbemerkt nichts mehr auf. Danach zeigt sie den echten Stand."""
    from tests.test_bridge import FakeApp
    from zeitspur.timeline_ui.bridge import Bridge

    app = FakeApp(storage, key)
    app.first_run = True
    assert Bridge(app).get_config()["autostart"] is True
    assert not autostart.is_enabled()                       # nur vorgeschlagen, noch nichts angelegt
    app.first_run = False
    assert Bridge(app).get_config()["autostart"] is False
