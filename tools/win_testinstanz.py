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


def _prepare(folder: Path) -> None:
    data = folder / "daten"
    data.mkdir(parents=True, exist_ok=True)
    for f in glob.glob(str(data / "zeitspur.db*")) + glob.glob(str(data / "key.bin")):
        os.remove(f)
    cfg = data / "config.yaml"
    if not cfg.exists():   # sonst käme die Ersteinrichtung
        cfg.write_text(f"db_path: {(data / 'zeitspur.db').as_posix()}\n", encoding="utf-8")
    os.environ["ZEITSPUR_DATA_DIR"] = str(data)
    os.environ["ZEITSPUR_WINUI"] = "1"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ordner", type=Path, default=Path(tempfile.gettempdir()) / "zeitspur-testinstanz")
    parser.add_argument("--demo", type=int, metavar="TAGE", default=2)
    parser.add_argument("--dicht", action="store_true", help="ein dichter Tag auf drei Monitoren")
    args, rest = parser.parse_known_args()
    _prepare(args.ordner)

    from mac_testinstanz import _seed_demo   # dieselben erfundenen Daten wie am Mac
    from zeitspur import autostart, service_main, winnative, winutil

    if winnative.exe_path() is None:
        print("ZeitspurUI.exe fehlt - erst in windows/ZeitspurUI bauen.", file=sys.stderr)
        return 1
    winutil.message_box = lambda *a, **k: 7            # nie ein Dialog: "Nein"
    autostart.enable = autostart.disable = lambda: False   # die Testinstanz fasst den Autostart nicht an
    _seed_demo(args.demo, dense=args.dicht)

    # Ohne --show bleibt das Webseiten-Fenster versteckt; sobald Zeitspur bereit ist, geht die native Oberfläche auf.
    from zeitspur.app import App

    original = App.bootstrap

    def bootstrap(self, *a, **k):
        result = original(self, *a, **k)
        self.ready.wait(60)
        self.show_window()
        return result

    App.bootstrap = bootstrap
    return service_main.main(rest)


if __name__ == "__main__":
    sys.exit(main())
