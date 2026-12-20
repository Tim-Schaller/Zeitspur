"""Browser-Verlauf am Mac: Safari, Edge, Chrome, Brave, Vivaldi, Arc, Opera und Firefox. Gegenstück zu den
Windows-Pfaden in browser_history.py - Lesen, Surf-Phasen und Ausschlüsse kommen unverändert von dort.

Wo die Verläufe liegen:
    Chromium-Browser   ~/Library/Application Support/<Browser>/<Profil>/History
    Firefox            ~/Library/Application Support/Firefox/Profiles/<Profil>/places.sqlite
    Safari             ~/Library/Safari/History.db - geschützt: lesbar erst mit Festplattenvollzugriff für
                       Zeitspur. Ohne ihn verweigert macOS still (keine Rückfrage); die übrigen Browser laufen weiter.
Auch die Ordner der anderen Browser schützt macOS inzwischen ("Daten von anderen Apps"): Ohne
Festplattenvollzugriff (oder die Zustimmung in der Rückfrage) verweigert es das Auflisten. Deshalb fasst nur der
Abgleich eines hinzugefügten Plugins die Ordner an; die Beschreibung im Plugin-Fenster prüft nur, ob es sie gibt.
Safari bekommt per iCloud auch den Verlauf von iPhone und iPad. Solche Besuche (history_visits.origin != 0)
werden übersprungen - der Zeitstrahl zeigt nur, was an diesem Mac geschah. Ebenso Weiterleitungen und Seiten,
die nicht geladen wurden.
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from . import browser_history
from .browser_history import Profile, Visit

log = logging.getLogger(__name__)

SAFARI_EPOCH_S = 978_307_200       # 2001-01-01 -> 1970-01-01 in Sekunden (Core Data)
FDA_HINT = ("Festplattenvollzugriff für Zeitspur einschalten (Systemeinstellungen › Datenschutz & "
            "Sicherheit › Festplattenvollzugriff)")


class BrowsersBlocked(Exception):
    """macOS sperrt die Verläufe aller gefundenen Browser (Festplattenvollzugriff fehlt)."""


def _support() -> Path:
    return Path.home() / "Library" / "Application Support"


def _safari() -> Path:
    return Path.home() / "Library" / "Safari" / "History.db"


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:                # Safari-Ordner ohne Festplattenvollzugriff
        return False


def _roots(support: Path) -> list[tuple[str, Path, str]]:
    """(Browser, Ordner, Art): Art "profiles" = Unterordner Default/Profile N, "single" = History direkt darin."""
    return [("Edge", support / "Microsoft Edge", "profiles"),
            ("Chrome", support / "Google" / "Chrome", "profiles"),
            ("Brave", support / "BraveSoftware" / "Brave-Browser", "profiles"),
            ("Vivaldi", support / "Vivaldi", "profiles"),
            ("Arc", support / "Arc" / "User Data", "profiles"),
            ("Chromium", support / "Chromium", "profiles"),
            ("Opera", support / "com.operasoftware.Opera", "single"),
            ("Opera GX", support / "com.operasoftware.OperaGX", "single"),
            ("Firefox", support / "Firefox" / "Profiles", "firefox")]


def installed_browsers(support: Path | None = None, safari: Path | None = None) -> list[str]:
    """Welche Browser es gibt - nur am Vorhandensein ihres Ordners erkannt, ohne hineinzusehen (keine Rückfrage)."""
    support = support or _support()
    safari = safari or _safari()
    names = ["Safari"] if safari.parent.exists() else []
    return names + [b for b, root, _ in _roots(support) if root.exists()]


def scan(support: Path | None = None, safari: Path | None = None) -> tuple[list[Profile], list[str]]:
    """(lesbare Profile, Browser, deren Ordner macOS sperrt)."""
    support = support or _support()
    safari = safari or _safari()
    found: list[Profile] = []
    blocked: list[str] = []
    if _is_file(safari) and _readable(safari):
        found.append(Profile("Safari", "Standard", safari, "safari"))
    elif safari.parent.exists():
        blocked.append("Safari")
    for browser, root, kind in _roots(support):
        if not root.exists():
            continue
        try:
            if kind == "single":
                if (root / "History").is_file() and _readable(root / "History"):
                    found.append(Profile(browser, "Standard", root / "History", "chromium"))
                continue
            for profile in sorted(root.iterdir()):
                if kind == "firefox":
                    if (profile / "places.sqlite").is_file():
                        found.append(Profile(browser, profile.name.split(".", 1)[-1], profile / "places.sqlite",
                                             "firefox"))
                elif ((profile.name == "Default" or profile.name.startswith("Profile "))
                      and (profile / "History").is_file()):
                    found.append(Profile(browser, profile.name, profile / "History", "chromium"))
        except PermissionError:
            blocked.append(browser)
    return found, blocked


def find_profiles(support: Path | None = None, safari: Path | None = None) -> list[Profile]:
    return scan(support, safari)[0]


def _readable(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            f.read(16)
        return True
    except OSError:
        return False


def read_safari(profile: Profile, start_ms: int, end_ms: int) -> list[Visit]:
    rows = browser_history._query(
        profile,
        "SELECT v.visit_time, i.url, v.title FROM history_visits v JOIN history_items i ON i.id = v.history_item "
        "WHERE v.visit_time >= ? AND v.visit_time < ? AND v.origin = 0 AND v.load_successful = 1 "
        "AND v.redirect_destination IS NULL ORDER BY v.visit_time",
        (start_ms / 1000 - SAFARI_EPOCH_S, end_ms / 1000 - SAFARI_EPOCH_S))
    return [Visit(int(round((t + SAFARI_EPOCH_S) * 1000)), url or "", title or "", profile.browser)
            for t, url, title in rows]


def read_visits(profile: Profile, start_ms: int, end_ms: int) -> list[Visit]:
    if profile.engine == "safari":
        return read_safari(profile, start_ms, end_ms)
    return browser_history.read_visits(profile, start_ms, end_ms)


def fetch_phases(window_start: int, window_end: int, *, exclude_domains: list[str], store_titles: bool,
                 title_patterns, profiles: list[Profile] | None = None) -> list[dict]:
    from .plugins import PluginError

    visits: list[Visit] = []
    errors = []
    if profiles is None:
        profiles, blocked = scan()
        if blocked and not profiles:
            raise BrowsersBlocked(blocked_text(blocked))
    for profile in profiles:
        try:
            visits.extend(read_visits(profile, window_start, window_end))
        except (sqlite3.Error, OSError) as e:
            log.warning("Verlauf von %s (%s) nicht lesbar: %s", profile.browser, profile.name, e)
            errors.append(f"{profile.browser}: {e}")
    if errors and not visits:
        # Nichts lesbar: lieber Fehler als eine leere Liste - die würde gespeicherte Phasen löschen
        raise PluginError("Browser-Verlauf nicht lesbar (" + "; ".join(errors) + ")")
    return browser_history.phases(visits, exclude_domains=exclude_domains, title_patterns=title_patterns,
                                  store_titles=store_titles)


def blocked_text(blocked: list[str]) -> str:
    return f"Gesperrt von macOS: {', '.join(blocked)} – {FDA_HINT}." if blocked else ""


def describe_profiles() -> str:
    profiles, blocked = scan()
    hint = (" " + blocked_text(blocked)) if blocked else ""
    if not profiles:
        return ("Kein lesbarer Verlauf." if blocked else "Kein unterstützter Browser mit Verlauf gefunden.") + hint
    names = [f"{p.browser} ({p.name})" if p.name not in ("Default", "Standard") else p.browser for p in profiles]
    return "Bereit. Gefundene Verläufe: " + ", ".join(names) + "." + hint
