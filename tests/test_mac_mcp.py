"""MCP-Server am Mac: Registrierung in Claude Desktop (~/Library/Application Support/Claude), Prozesserkennung.

Jeder Test hat ein eigenes Home (tests/conftest.py): die echte Claude-Desktop-Konfiguration bleibt unberuehrt."""
import json
import sys
from pathlib import Path

import psutil
import pytest

from zeitspur import mcp_server, winutil

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Mac-Pfade")

APP = "/Applications/Claude.app/Contents/MacOS/Claude"


def _config() -> Path:
    return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"


def test_home_ist_isoliert():
    assert "pytest" in str(Path.home()) or "tmp" in str(Path.home()).lower()


def test_konfiguration_liegt_unter_library():
    assert mcp_server.claude_desktop_config_paths() == [_config()]


def test_eintragen_behaelt_andere_server_und_legt_sicherung_an():
    _config().parent.mkdir(parents=True)
    _config().write_text(json.dumps({"theme": "dark", "mcpServers": {"Andere": {"command": "x"}}}), encoding="utf-8")
    assert mcp_server.register_claude_desktop() == [_config()]
    data = json.loads(_config().read_text(encoding="utf-8"))
    assert data["theme"] == "dark" and data["mcpServers"]["Andere"] == {"command": "x"}
    assert data["mcpServers"]["Zeitspur"] == mcp_server.server_command()
    assert _config().with_suffix(".json.bak").exists()


def test_eintragen_legt_die_datei_an():
    assert mcp_server.register_claude_desktop() == [_config()]
    assert json.loads(_config().read_text(encoding="utf-8")) == {"mcpServers": {"Zeitspur": mcp_server.server_command()}}


def test_startkommando_des_app_pakets(monkeypatch, tmp_path):
    exe = tmp_path / "Zeitspur.app" / "Contents" / "MacOS" / "Zeitspur"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys.executable", str(exe))
    assert mcp_server.server_command() == {"command": str(exe.resolve()), "args": ["--mcp"]}


def test_startkommando_im_quelltext():
    cmd = mcp_server.server_command()
    assert cmd["args"] == ["-m", "zeitspur.mcp_server"] and Path(cmd["command"]).name.startswith("python")


@pytest.mark.parametrize("exe, expected", [
    (APP, True),
    (str(Path.home() / "Applications" / "Claude.app" / "Contents" / "MacOS" / "Claude"), True),
    ("/Applications/Claude.app/Contents/Frameworks/Claude Helper.app/Contents/MacOS/Claude Helper", False),
    ("/Users/max/.local/bin/claude", False),                     # Claude Code
    (None, False),
])
def test_claude_desktop_wird_erkannt(exe, expected):
    assert mcp_server.is_claude_desktop_app(exe) is expected


class _Proc:
    def __init__(self, name, exe):
        self.info = {"name": name}
        self._exe = exe

    def exe(self):
        if isinstance(self._exe, Exception):
            raise self._exe
        return self._exe


def test_laeuft_claude_desktop(monkeypatch):
    procs = [_Proc("Finder", "/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder"),
             _Proc("claude", "/Users/max/.local/bin/claude"),
             _Proc("Claude", psutil.AccessDenied(4711))]
    monkeypatch.setattr(psutil, "process_iter", lambda *a, **k: iter(procs))
    assert mcp_server.claude_desktop_running() is False
    procs.append(_Proc("Claude", APP))
    assert mcp_server.claude_desktop_running() is True


def test_konsole_weigert_sich_bei_laufendem_claude(monkeypatch, capsys):
    monkeypatch.setattr(mcp_server, "_setup_logging", lambda: None)
    monkeypatch.setattr(mcp_server, "claude_desktop_running", lambda: True)
    assert mcp_server.main(["--register-claude-desktop"]) == mcp_server.EXIT_CLAUDE_DESKTOP_RUNNING
    out = capsys.readouterr().out
    assert "⌘Q" in out and "Taskleiste" not in out and not _config().exists()


def test_menueleiste_traegt_erst_nach_beenden_ein(monkeypatch):
    from zeitspur import macmenubar

    running = [True, False]
    boxes = []
    monkeypatch.setattr(mcp_server, "claude_desktop_running", lambda: running.pop(0))
    monkeypatch.setattr(winutil, "message_box",
                        lambda text, title="Zeitspur", flags=0x40: boxes.append((text, flags)) or mcp_server.IDRETRY)
    icon = macmenubar.MenuBarIcon(object())
    icon._register_claude()
    assert "⌘Q" in boxes[0][0] and boxes[0][1] == mcp_server.MB_RETRYCANCEL_WARNING
    assert "eingetragen" in boxes[1][0]
    assert json.loads(_config().read_text(encoding="utf-8"))["mcpServers"]["Zeitspur"] == mcp_server.server_command()


def test_menueleiste_abbrechen_schreibt_nichts(monkeypatch):
    from zeitspur import macmenubar

    monkeypatch.setattr(mcp_server, "claude_desktop_running", lambda: True)
    monkeypatch.setattr(winutil, "message_box", lambda text, title="Zeitspur", flags=0x40: 2)   # Abbrechen
    macmenubar.MenuBarIcon(object())._register_claude()
    assert not _config().exists()
