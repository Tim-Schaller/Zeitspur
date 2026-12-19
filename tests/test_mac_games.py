"""Spielerkennung am Mac (macgames): App-Kategorie, Steam-Bibliothek, Launcher, Minecraft Java, Zwischenspeicher.

Die App-Pakete sind erfundene Ordner in tmp_path; den echten Prozessbaum liest kein Test (conftest sperrt ihn)."""
import plistlib
import sys

import pytest

from zeitspur import macgames, winutil

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Spielerkennung am Mac")


def bundle(root, name, category=None):
    app = root / f"{name}.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    info = {"CFBundleName": name}
    if category is not None:
        info["LSApplicationCategoryType"] = category
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(info, f)
    return app


def window(pid, name, path, title=""):
    return winutil.WindowInfo(1, title, pid, name, None if path is None else str(path), (0, 0, 1920, 1080))


@pytest.mark.parametrize("category, expected", [
    ("public.app-category.games", True),
    ("public.app-category.action-games", True),
    ("public.app-category.role-playing-games", True),
    ("PUBLIC.APP-CATEGORY.PUZZLE-GAMES", True),
    ("public.app-category.productivity", False),
    ("public.app-category.developer-tools", False),
    ("com.example.games", False),
    ("", False),
    (None, False),
])
def test_kategorie(category, expected):
    assert macgames.is_game_category(category) is expected


def test_app_mit_spiele_kategorie_ist_ein_spiel(tmp_path):
    spiel = bundle(tmp_path, "Beispielspiel", "public.app-category.action-games")
    assert macgames.is_game(window(10, "Beispielspiel", spiel))
    # auch über die ausführbare Datei im Paket
    assert macgames.is_game(window(11, "Beispielspiel", spiel / "Contents" / "MacOS" / "Beispielspiel"))


def test_gewoehnliche_app_ist_kein_spiel_auch_nicht_vom_launcher_gestartet(tmp_path, monkeypatch):
    app = bundle(tmp_path, "Textverarbeitung", "public.app-category.productivity")
    launcher = bundle(tmp_path, "Beispiel Launcher", "public.app-category.games")
    monkeypatch.setattr(macgames, "_parent_pid", lambda pid: 99)
    monkeypatch.setattr(macgames, "_process_path", lambda pid: str(launcher))
    assert not macgames.is_game(window(10, "Textverarbeitung", app))
    ohne_kategorie = bundle(tmp_path, "Notizen", None)
    assert not macgames.is_game(window(11, "Notizen", ohne_kategorie))


def test_steam_bibliothek_ist_ein_spiel(tmp_path):
    lib = tmp_path / "Steam" / "steamapps" / "common" / "Beispielspiel"
    spiel = bundle(lib, "Beispielspiel", None)         # ohne Kategorie, trotzdem ein Spiel
    assert macgames.is_game(window(10, "Beispielspiel", spiel))


def test_programm_ohne_paket_erbt_die_einordnung_seines_launchers(tmp_path, monkeypatch):
    launcher = bundle(tmp_path, "Beispiel Launcher", "public.app-category.games")
    shell = tmp_path / "bin" / "sh"
    tree = {300: 200, 200: 100}                          # java -> Hilfsprozess -> Launcher
    paths = {200: str(shell), 100: str(launcher / "Contents" / "MacOS" / "Beispiel Launcher")}
    monkeypatch.setattr(macgames, "_parent_pid", lambda pid: tree.get(pid))
    monkeypatch.setattr(macgames, "_process_path", lambda pid: paths.get(pid))
    java = tmp_path / "runtime" / "jdk" / "Contents" / "Home" / "bin" / "java"
    assert macgames.is_game(window(300, "java", java, "Beispielwelt"))


def test_ohne_spiel_als_vorfahr_kein_spiel(tmp_path, monkeypatch):
    terminal = bundle(tmp_path, "Terminal", "public.app-category.utilities")
    tree = {300: 200, 200: 100}
    paths = {200: "/bin/zsh", 100: str(terminal)}
    monkeypatch.setattr(macgames, "_parent_pid", lambda pid: tree.get(pid))
    monkeypatch.setattr(macgames, "_process_path", lambda pid: paths.get(pid))
    assert not macgames.is_game(window(300, "python3", "/usr/bin/python3", "Skript"))


def test_launcher_suche_endet_nach_wenigen_ebenen(tmp_path, monkeypatch):
    launcher = bundle(tmp_path, "Beispiel Launcher", "public.app-category.games")
    asked = []

    def parent(pid):
        asked.append(pid)
        return pid - 1

    monkeypatch.setattr(macgames, "_parent_pid", parent)
    monkeypatch.setattr(macgames, "_process_path", lambda pid: str(launcher) if pid == 10 else "/bin/sh")
    assert not macgames.is_game(window(100, "werkzeug", "/usr/local/bin/werkzeug"))
    assert len(asked) == macgames.MAX_LAUNCHER_DEPTH


def test_minecraft_java_am_fenstertitel(monkeypatch):
    assert macgames.is_game(window(10, "java", "/opt/jdk/bin/java", "Minecraft* 1.21.4 - Einzelspieler"))
    assert macgames.is_game(window(10, "Java", None, "Minecraft 1.21.4"))
    assert not macgames.is_game(window(10, "java", "/opt/jdk/bin/java", "Beispiel-Werkzeug"))
    # ein Browser mit Minecraft im Titel ist kein Spiel
    assert not macgames.is_game(window(11, "Safari", "/Applications/Safari.app", "Minecraft Wiki"))


def test_kein_fenster_kein_spiel():
    assert not macgames.is_game(None)
    assert not macgames.is_game(window(0, "", None))


def test_urteil_und_info_plist_werden_nur_einmal_gelesen(tmp_path, monkeypatch):
    spiel = bundle(tmp_path, "Beispielspiel", "public.app-category.games")
    loads = []
    real_load = plistlib.load
    monkeypatch.setattr(macgames.plistlib, "load", lambda f: loads.append(1) or real_load(f))
    for _ in range(20):
        assert macgames.is_game(window(10, "Beispielspiel", spiel))
    assert macgames.is_game(window(12, "Beispielspiel", spiel))      # zweiter Prozess derselben App
    assert len(loads) == 1


def test_kaputte_info_plist_heisst_kein_spiel(tmp_path):
    app = tmp_path / "Kaputt.app" / "Contents"
    app.mkdir(parents=True)
    (app / "Info.plist").write_bytes(b"kein plist")
    assert not macgames.is_game(window(10, "Kaputt", tmp_path / "Kaputt.app"))


def test_zwischenspeicher_bleibt_begrenzt(tmp_path, monkeypatch):
    monkeypatch.setattr(macgames, "CACHE_MAX", 5)
    for pid in range(1, 30):
        macgames.is_game(window(pid, "werkzeug", f"/Applications/Werkzeug{pid}.app"))
    assert len(macgames._verdicts) <= 5 and len(macgames._categories) <= 5
