"""Spielerkennung unter Windows (zeitspur/wingames.py) - läuft auf jeder Plattform mit erfundenen Pfaden."""
from __future__ import annotations

import types

import pytest

from zeitspur import wingames


@pytest.fixture(autouse=True)
def _frisch(monkeypatch):
    monkeypatch.setattr(wingames, "_verdicts", {})
    monkeypatch.setattr(wingames, "_store", (0.0, frozenset()))
    monkeypatch.setattr(wingames, "_read_game_store", lambda: frozenset())
    monkeypatch.setattr(wingames, "d3d_fullscreen", lambda: False)
    monkeypatch.setattr(wingames, "_parent", lambda pid: None)


def win(exe=None, name="spiel.exe", title="Beispielspiel", pid=4242):
    return types.SimpleNamespace(pid=pid, process_name=name, title=title, exe_path=exe)


@pytest.mark.parametrize("exe", [
    r"C:\Program Files (x86)\Steam\steamapps\common\Beispielspiel\spiel.exe",
    r"D:\SteamLibrary\steamapps\common\Beispiel\bin\x64\spiel.exe",
    r"C:\Program Files\Epic Games\Beispiel\spiel.exe",
    r"C:\XboxGames\Beispiel\Content\spiel.exe",
    r"C:\Riot Games\Beispiel\spiel.exe",
])
def test_spielebibliotheken(exe):
    assert wingames.is_game(win(exe)) is True


@pytest.mark.parametrize("exe", [
    r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
    r"C:\Users\max\AppData\Local\Programs\Microsoft VS Code\Code.exe",
    None,
])
def test_gewoehnliche_programme(exe):
    assert wingames.is_game(win(exe, name="WINWORD.EXE", title="Angebot.docx - Word")) is False


def test_game_bar_liste(monkeypatch):
    exe = r"C:\Spiele\Beispiel\Beispiel.exe"
    monkeypatch.setattr(wingames, "_read_game_store", lambda: frozenset({exe.lower()}))
    assert wingames.is_game(win(exe)) is True


def test_d3d_vollbild_gilt_als_spiel(monkeypatch):
    monkeypatch.setattr(wingames, "d3d_fullscreen", lambda: True)
    assert wingames.is_game(win(r"C:\Irgendwo\programm.exe")) is True


def test_minecraft_java():
    assert wingames.is_game(win(r"C:\Program Files\Java\bin\javaw.exe", name="javaw.exe", title="Minecraft 1.21")) is True
    assert wingames.is_game(win(r"C:\Program Files\Java\bin\javaw.exe", name="javaw.exe", title="Eclipse")) is False


def test_vom_spiele_launcher_gestartet(monkeypatch):
    launcher = r"C:\Program Files (x86)\Steam\steamapps\common\Beispiel\launcher.exe"
    monkeypatch.setattr(wingames, "_parent", lambda pid: (100, launcher) if pid == 4242 else None)
    assert wingames.is_game(win(r"C:\Temp\hilfsprogramm.exe")) is True


def test_urteil_wird_zwischengespeichert(monkeypatch):
    calls = []
    monkeypatch.setattr(wingames, "_decide", lambda pid, path: calls.append(pid) or False)
    for _ in range(5):
        wingames.is_game(win(r"C:\Temp\programm.exe"))
    assert calls == [4242]


def test_ohne_fenster_kein_spiel():
    assert wingames.is_game(None) is False
