#!/bin/zsh
# Baut Zeitspur.app (macOS, Apple Silicon) - Gegenstück zu build.ps1.
#
#   ./build_mac.sh            Tests, Programmsymbol, PyInstaller, Signatur, Prüfung
#   ./build_mac.sh --no-tests ohne Testlauf
#
# Signatur: ZEITSPUR_SIGN_IDENTITY = Name eines Codesignatur-Zertifikats im Schlüsselbund. Ohne Angabe wird ein
# vorhandenes "Zeitspur Entwicklung" genommen, sonst ad hoc signiert - dann verliert Zeitspur nach jedem Neubau
# die Freigabe für Bildschirmaufnahmen und fragt erneut nach dem Schlüsselbund-Zugriff.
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

echo "== Native Oberfläche (SwiftUI)"
# Die SwiftUI-Makros gibt es nur mit Xcode (nicht in den Command Line Tools) - deshalb dessen Werkzeuge, ohne die
# Systemeinstellung (xcode-select) zu ändern. ZEITSPUR_OHNE_NATIV=1 baut ohne (dann zeigt Zeitspur die Webseite).
if [[ -z "${ZEITSPUR_OHNE_NATIV:-}" ]]; then
  XCODE_DEV="${ZEITSPUR_XCODE:-/Applications/Xcode.app/Contents/Developer}"
  [[ -d "$XCODE_DEV" ]] || { echo "Xcode fehlt ($XCODE_DEV) - installieren oder ZEITSPUR_OHNE_NATIV=1 setzen"; exit 1; }
  DEVELOPER_DIR="$XCODE_DEV" swift build -c release --package-path mac/ZeitspurUI
else
  rm -f mac/ZeitspurUI/.build/release/libZeitspurUI.dylib
  echo "   übersprungen (ZEITSPUR_OHNE_NATIV)"
fi

echo "== PyInstaller"
$PY -m PyInstaller --noconfirm --clean zeitspur-mac.spec

APP=dist/Zeitspur.app
IDENTITY="${ZEITSPUR_SIGN_IDENTITY:--}"
echo "== Signatur (${IDENTITY})"
if [[ "$IDENTITY" == "-" ]]; then
  echo "   Hinweis: ad hoc signiert - die Bildschirmaufnahme-Freigabe gilt nur für genau diesen Build."
fi
codesign --force --deep --sign "$IDENTITY" --identifier io.github.tim-schaller.Zeitspur "$APP"
codesign --verify --deep --strict "$APP"
codesign -dv "$APP" 2>&1 | grep -E "Identifier|Authority|Signature" || true

echo "== Prüfung"
"$APP/Contents/MacOS/Zeitspur" --version
/usr/libexec/PlistBuddy -c "Print :LSUIElement" "$APP/Contents/Info.plist" | grep -q true
if [[ -z "${ZEITSPUR_OHNE_NATIV:-}" ]]; then
  [[ -f "$APP/Contents/Frameworks/libZeitspurUI.dylib" ]] || { echo "Native Oberfläche fehlt im App-Paket"; exit 1; }
  echo "Native Oberfläche: enthalten"
fi
echo "Fertig: $APP"
