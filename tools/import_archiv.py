"""Umzugsarchiv einspielen (Gegenstueck zu export_archiv.py) - unter Windows und am Mac.

Aufruf (im Repo-Ordner, mit der Python-Umgebung des Projekts, Zeitspur vorher BEENDEN):

    python tools/import_archiv.py ARCHIV [--data-dir ORDNER] [--replace] [--keine-einstellungen]

Der Datenbankschluessel wird mit dem Schutz dieses Rechners neu verpackt (Windows: DPAPI, Mac: Schluesselbund).
Liegt schon eine Datenbank im Datenordner, geschieht nichts, ausser mit --replace: dann wird die vorhandene unter
dem Namen *.vor-import-<Zeitstempel> beiseitegelegt (nicht geloescht). Details: docs/umzugsarchiv.md.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zeitspur import archive, config  # noqa: E402


def _progress(stage: str, done: int, total: int) -> None:
    if total:
        print(f"\r{stage}: {done / 1_048_576:,.0f} / {total / 1_048_576:,.0f} MB ({done * 100 // total} %)", end="", flush=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("archive", help="Umzugsarchiv (*.zeitspur-archiv)")
    p.add_argument("--data-dir", help="Datenordner (Standard: der von Zeitspur auf diesem Rechner)")
    p.add_argument("--replace", action="store_true", help="vorhandene Datenbank beiseitelegen und ersetzen")
    p.add_argument("--keine-einstellungen", action="store_true", help="config.yaml aus dem Archiv nicht uebernehmen")
    args = p.parse_args(argv)

    src = Path(args.archive)
    if not src.is_file():
        print(f"{src} nicht gefunden.", file=sys.stderr)
        return 2
    data = Path(args.data_dir) if args.data_dir else config.data_dir()
    print(f"Ziel: {data}")
    pw = getpass.getpass("Passwort des Archivs: ")
    try:
        m = archive.import_archive(src, pw, data, replace=args.replace, use_config=not args.keine_einstellungen,
                                   progress=_progress)
    except archive.ArchiveError as e:
        print(f"\nFehler: {e}", file=sys.stderr)
        return 1
    print(f"\nFertig: {m['entries']:,} Eintraege aus Zeitspur {m['app_version']} ({m['source_platform']}) eingespielt.")
    if m["backup"]:
        print(f"Die bisherige Datenbank liegt als *.vor-import-{m['backup']} im Datenordner.")
    print("Zugangsdaten der Plugins bitte neu eingeben; danach Zeitspur starten.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
