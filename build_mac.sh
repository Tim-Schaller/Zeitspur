#!/bin/zsh
# Baut Zeitspur.app (macOS, Apple Silicon) - Gegenstueck zu build.ps1.
#
#   ./build_mac.sh            Tests, Programmsymbol, PyInstaller, Signatur, Pruefung
#   ./build_mac.sh --no-tests ohne Testlauf
#
# Signatur: ZEITSPUR_SIGN_IDENTITY = Name eines Codesignatur-Zertifikats im Schluesselbund. Ohne Angabe wird ein
# vorhandenes "Zeitspur Entwicklung" genommen, sonst ad hoc signiert - dann verliert Zeitspur nach jedem Neubau
# die Freigabe fuer Bildschirmaufnahmen und fragt erneut nach dem Schluesselbund-Zugriff.
set -euo pipefail
cd "${0:A:h}"

PY=.venv/bin/python
[[ -x $PY ]] || { echo "Keine .venv - zuerst: uv venv --python 3.13 .venv && uv pip install -r requirements-dev.txt"; exit 1; }

if [[ "${1:-}" != "--no-tests" ]]; then
  echo "== Tests"
  $PY -m pytest -q
fi

echo "== Programmsymbol"
$PY tools/make_icns.py

DEFAULT_IDENTITY="Zeitspur Entwicklung"
if [[ -z "${ZEITSPUR_SIGN_IDENTITY:-}" ]] && security find-identity -p codesigning | grep -q "\"$DEFAULT_IDENTITY\""; then
  export ZEITSPUR_SIGN_IDENTITY="$DEFAULT_IDENTITY"
fi

echo "== PyInstaller"
$PY -m PyInstaller --noconfirm --clean zeitspur-mac.spec

APP=dist/Zeitspur.app
IDENTITY="${ZEITSPUR_SIGN_IDENTITY:--}"
echo "== Signatur (${IDENTITY})"
if [[ "$IDENTITY" == "-" ]]; then
  echo "   Hinweis: ad hoc signiert - die Bildschirmaufnahme-Freigabe gilt nur fuer genau diesen Build."
fi
codesign --force --deep --sign "$IDENTITY" --identifier io.github.tim-schaller.Zeitspur "$APP"
codesign --verify --deep --strict "$APP"
codesign -dv "$APP" 2>&1 | grep -E "Identifier|Authority|Signature" || true

echo "== Pruefung"
"$APP/Contents/MacOS/Zeitspur" --version
/usr/libexec/PlistBuddy -c "Print :LSUIElement" "$APP/Contents/Info.plist" | grep -q true
echo "Fertig: $APP"
