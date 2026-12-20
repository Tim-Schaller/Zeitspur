"""Zeitspur-Testinstanz für die native Windows-Oberfläche (WinUI 3, windows/ZeitspurUI).

Startet Zeitspur aus dem Quelltext mit eigenem Datenordner, erfundenen Einträgen und ohne echte Aufnahme und
zeigt den Zeitstrahl in der nativen Oberfläche. Gedacht für die Entwicklungs-VM: Neben einem installierten
Zeitspur würde sie an dessen Einzelinstanz-Sperre scheitern.

    .venv\\Scripts\\python.exe tools\\win_testinstanz.py --demo 2 [--dicht] [--ordner PFAD]

Die Oberfläche muss vorher gebaut sein (dotnet build -c Release in windows/ZeitspurUI).
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _prepare(folder: Path, first_run: bool = False) -> None:
    data = folder / "daten"
    data.mkdir(parents=True, exist_ok=True)
    for f in glob.glob(str(data / "zeitspur.db*")) + glob.glob(str(data / "key.bin")):
        os.remove(f)
    cfg = data / "config.yaml"
    if first_run:
        cfg.unlink(missing_ok=True)   # ohne Konfiguration beginnt die Ersteinrichtung
    elif not cfg.exists():   # sonst käme die Ersteinrichtung
        cfg.write_text(f"db_path: {(data / 'zeitspur.db').as_posix()}\n", encoding="utf-8")
    os.environ["ZEITSPUR_DATA_DIR"] = str(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ordner", type=Path, default=Path(tempfile.gettempdir()) / "zeitspur-testinstanz")
    parser.add_argument("--demo", type=int, metavar="TAGE", default=2)
    parser.add_argument("--dicht", action="store_true", help="ein dichter Tag auf drei Monitoren")
    parser.add_argument("--ersteinrichtung", action="store_true", help="ohne Konfiguration starten (Assistent)")
    args, rest = parser.parse_known_args()
    _prepare(args.ordner, first_run=args.ersteinrichtung)

    from mac_testinstanz import _seed_demo   # dieselben erfundenen Daten wie am Mac
    from zeitspur import autostart, service_main, winnative, winutil

    if winnative.exe_path() is None:
        print("ZeitspurUI.exe fehlt - erst in windows/ZeitspurUI bauen.", file=sys.stderr)
        return 1
    winutil.message_box = lambda *a, **k: 7            # nie ein Dialog: "Nein"
    autostart.enable = autostart.disable = lambda: False   # die Testinstanz fasst den Autostart nicht an
    if not args.ersteinrichtung:
        _seed_demo(args.demo, dense=args.dicht)
    return service_main.main(["--show", *rest])


if __name__ == "__main__":
    sys.exit(main())
