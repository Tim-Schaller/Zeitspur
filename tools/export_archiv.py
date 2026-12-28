"""Umzugsarchiv erzeugen: gesamte Zeitspur-Datenbank samt Schluessel passwortgeschuetzt in EINE Datei.

Aufruf (im Repo-Ordner, mit der Python-Umgebung des Projekts, unter DEMSELBEN Windows-Konto wie Zeitspur):

    python tools/export_archiv.py [ZIELDATEI] [--work-dir ORDNER]

Zeitspur darf dabei weiterlaufen (die Datenbank wird per VACUUM INTO konsistent gesichert). Auf dem Laufwerk
des Ziels bzw. des --work-dir wird voruebergehend so viel Platz wie die Datenbank gebraucht, am Ende liegt dort
die Archivdatei in ungefaehr derselben Groesse. Das Passwort wird abgefragt (mind. 8 Zeichen); ohne es ist das
Archiv - und damit der Schluessel zur Datenbank - nicht zu oeffnen. Format: siehe zeitspur/archive.py.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zeitspur import archive, config, crypto  # noqa: E402
from zeitspur.storage import SCHEMA_VERSION  # noqa: E402


def _progress(stage: str, done: int, total: int) -> None:
    if total:
        print(f"\r{stage}: {done / 1_048_576:,.0f} / {total / 1_048_576:,.0f} MB ({done * 100 // total} %)", end="", flush=True)
    else:
        print(f"{stage} ...", flush=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("target", nargs="?", help=f"Zieldatei (Standard: Downloads\\Zeitspur-Umzug-<Datum>{archive.SUFFIX})")
    p.add_argument("--work-dir", help="Ordner fuer die Zwischenkopie der Datenbank (Standard: neben der Zieldatei)")
    args = p.parse_args(argv)

    data = config.data_dir()
    db_path, key_file = data / config.DB_FILE_NAME, config.key_path()
    if not db_path.exists() or not key_file.exists():
        print(f"Keine Zeitspur-Daten in {data} gefunden.", file=sys.stderr)
        return 2
    target = Path(args.target) if args.target else Path.home() / "Downloads" / f"Zeitspur-Umzug-{date.today():%Y-%m-%d}{archive.SUFFIX}"
    if target.exists():
        print(f"{target} existiert schon - bitte anderen Namen waehlen.", file=sys.stderr)
        return 2

    # Ziel VOR der Passwortabfrage pruefen: ein nicht vorhandenes Laufwerk soll nicht erst danach auffallen
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"Der Zielordner {target.parent} ist nicht erreichbar ({e.strerror or e}).", file=sys.stderr)
        return 2
    pw = getpass.getpass("Passwort fuer das Archiv (mindestens 8 Zeichen): ")
    if pw != getpass.getpass("Passwort wiederholen: "):
        print("Die Passwoerter stimmen nicht ueberein.", file=sys.stderr)
        return 2
    key = crypto.unprotect_key(key_file.read_bytes())
    try:
        archive.create_archive(db_path=db_path, key=key, config_path=config.config_path(), target=target, password=pw,
                               schema_version=SCHEMA_VERSION, progress=_progress,
                               work_dir=Path(args.work_dir) if args.work_dir else None)
    except (archive.ArchiveError, OSError) as e:
        print(f"\nFehler: {e}", file=sys.stderr)
        return 1
    print(f"\nFertig: {target} ({target.stat().st_size / 1_048_576:,.0f} MB)")
    print("Nicht enthalten: Zugangsdaten der Plugins - die am neuen Rechner neu eingeben.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
