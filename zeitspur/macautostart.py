"""Automatischer Start beim Anmelden am Mac: LaunchAgent in ~/Library/LaunchAgents (keine Adminrechte).

Gegenstueck zum Run-Schluessel unter Windows (autostart.py), mit derselben Logik: Quelle der Wahrheit ist die
Datei selbst, nicht config.yaml. Der Eintrag startet Zeitspur mit --autostart (Fenster versteckt, Aufnahme startet
verzoegert). Ein- und Ausschalten schreibt bzw. loescht nur die Datei - launchd liest sie beim naechsten Anmelden.
Bewusst kein "launchctl bootout": das beendete ein gerade ueber den Autostart laufendes Zeitspur gleich mit.
"""
from __future__ import annotations

import logging
import os
import plistlib
import shlex
import sys
from pathlib import Path

log = logging.getLogger(__name__)

BUNDLE_ID = "io.github.tim-schaller.Zeitspur"
LABEL = BUNDLE_ID


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def program_arguments() -> list[str]:
    """Was beim Anmelden gestartet wird: die Programmdatei im App-Paket, im Quelltextbetrieb Python mit -c."""
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).resolve()), "--autostart"]
    root = Path(__file__).resolve().parents[1]
    code = f"import sys; sys.path.insert(0, {str(root)!r}); from zeitspur.service_main import run; run()"
    return [str(Path(sys.executable).resolve()), "-c", code, "--autostart"]


def command_line(args: list[str] | None = None) -> str:
    return " ".join(shlex.quote(a) for a in (args if args is not None else program_arguments()))


def build_plist(args: list[str]) -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": args,
        "RunAtLoad": True,
        "KeepAlive": False,                    # wer Zeitspur beendet, will es beendet haben
        "LimitLoadToSessionType": "Aqua",      # nur in einer grafischen Anmeldung
        "AssociatedBundleIdentifiers": [BUNDLE_ID],   # Systemeinstellungen zeigen "Zeitspur" samt Symbol
    }


def current_command() -> str | None:
    p = plist_path()
    try:
        with open(p, "rb") as f:
            data = plistlib.load(f)
    except FileNotFoundError:
        return None
    except (OSError, plistlib.InvalidFileException, ValueError) as e:
        log.warning("Autostart-Eintrag %s nicht lesbar: %s", p.name, e)
        return None
    args = data.get("ProgramArguments") if isinstance(data, dict) else None
    if not isinstance(args, list) or not args:
        return None
    return command_line([str(a) for a in args])


def enable() -> bool:
    p = plist_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".plist.tmp")
        with open(tmp, "wb") as f:
            plistlib.dump(build_plist(program_arguments()), f)
        os.chmod(tmp, 0o644)
        os.replace(tmp, p)
    except OSError as e:
        log.warning("Autostart konnte nicht aktiviert werden: %s", e)
        return False
    log.info("Autostart aktiviert: %s", p)
    return True


def disable() -> bool:
    try:
        plist_path().unlink()
    except FileNotFoundError:
        return True
    except OSError as e:
        log.warning("Autostart konnte nicht deaktiviert werden: %s", e)
        return False
    log.info("Autostart deaktiviert")
    return True
