"""Erzeugt assets/zeitspur.icns (Mac-Programmsymbol) aus dem per Pillow gezeichneten Symbol - wie make_icon.py
die .ico fuer Windows. Jede Groesse wird einzeln gezeichnet; iconutil baut daraus die .icns."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zeitspur.tray import make_icon_image  # noqa: E402

GREEN = (52, 168, 83)
SIZES = [16, 32, 128, 256, 512]


def build(out: Path) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "zeitspur.iconset"
        iconset.mkdir()
        for n in SIZES:
            make_icon_image(GREEN, n).save(iconset / f"icon_{n}x{n}.png")
            make_icon_image(GREEN, n * 2).save(iconset / f"icon_{n}x{n}@2x.png")
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)
    return out


if __name__ == "__main__":
    if shutil.which("iconutil") is None:
        sys.exit("iconutil fehlt (nur am Mac verfügbar)")
    target = build(ROOT / "assets" / "zeitspur.icns")
    print(f"Symbol geschrieben: {target} ({target.stat().st_size} Bytes)")
