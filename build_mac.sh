#!/bin/zsh
# Baut Zeitspur.app (macOS, Apple Silicon) - Gegenstück zu build.ps1.
#
#   ./build_mac.sh             Tests, Programmsymbol, PyInstaller, Signatur, Prüfung
#   ./build_mac.sh --no-tests  ohne Testlauf
#   ./build_mac.sh --release   zum Weitergeben: Developer ID, Notarisierung bei Apple, dist/Zeitspur-<Version>.dmg
#
# Signatur: ZEITSPUR_SIGN_IDENTITY = Name (oder SHA-1) eines Codesignatur-Zertifikats im Schlüsselbund. Ohne Angabe
# wird ein vorhandenes "Apple Development"-Zertifikat genommen (mit Team-ID - nur damit bekommt der Fokusfilter
# Werte), sonst "Zeitspur Entwicklung", sonst ad hoc signiert - dann verliert Zeitspur nach jedem Neubau die
# Freigabe für Bildschirmaufnahmen und fragt erneut nach dem Schlüsselbund-Zugriff.
#
# --release nimmt ein "Developer ID Application"-Zertifikat und den Notarisierungs-Zugang aus dem Schlüsselbund
# (Profil ZEITSPUR_NOTARY_PROFILE, Standard "zeitspur-notary"; einmalige Einrichtung: README, macOS › Weitergeben).
# Es baut nur aus einem committeten Stand und immer mit Tests, damit das Disk-Image genau dem Quellcode im Repo
# entspricht. Hochgeladen oder veröffentlicht wird nichts.
set -euo pipefail
cd "${0:A:h}"

RUN_TESTS=1
RELEASE=0
for arg in "$@"; do
  case "$arg" in
    --no-tests) RUN_TESTS=0 ;;
    --release)  RELEASE=1 ;;
    *) echo "Unbekannte Option: $arg (erlaubt: --no-tests, --release)"; exit 1 ;;
  esac
done

PY=.venv/bin/python
[[ -x $PY ]] || { echo "Keine .venv - zuerst: uv venv --python 3.13 .venv && uv pip install -r requirements-dev.txt"; exit 1; }

NOTARY_PROFILE="${ZEITSPUR_NOTARY_PROFILE:-zeitspur-notary}"
if (( RELEASE )); then
  # Alles, was erst nach dem langen Bauen scheitern würde, vorher prüfen.
  echo "== Release-Voraussetzungen"
  (( RUN_TESTS )) || { echo "--release läuft immer mit Tests (ohne --no-tests aufrufen)"; exit 1; }
  if [[ -n "$(git status --porcelain)" ]]; then
    echo "Release nur aus einem committeten Stand - erst committen (git status zeigt die Änderungen)"; exit 1
  fi
  IDENTITIES=$(security find-identity -v -p codesigning)
  RELEASE_IDENTITY="${ZEITSPUR_SIGN_IDENTITY:-$(awk '/"Developer ID Application: /{print $2; exit}' <<< "$IDENTITIES")}"
  RELEASE_LINE=$([[ -n "$RELEASE_IDENTITY" ]] && grep -F -- "$RELEASE_IDENTITY" <<< "$IDENTITIES" || true)
  if [[ "$RELEASE_LINE" != *'"Developer ID Application: '* ]]; then
    echo "Kein Developer-ID-Zertifikat im Schlüsselbund. Einmalig anlegen: Xcode › Einstellungen › Accounts ›"
    echo "Manage Certificates … › + › Developer ID Application (siehe README, macOS › Weitergeben)"; exit 1
  fi
  export ZEITSPUR_SIGN_IDENTITY="$RELEASE_IDENTITY"
  if ! NOTARY_CHECK=$(xcrun notarytool history --keychain-profile "$NOTARY_PROFILE" 2>&1); then
    echo "Notarisierung nicht möglich (Profil \"$NOTARY_PROFILE\"): $(head -1 <<< "$NOTARY_CHECK")"
    echo "Einmalig einrichten: xcrun notarytool store-credentials $NOTARY_PROFILE --apple-id <Apple-ID> --team-id <Team-ID>"
    echo "(siehe README, macOS › Weitergeben)"; exit 1
  fi
  echo "   Developer-ID-Zertifikat und Notarisierungs-Zugang vorhanden"
fi

if (( RUN_TESTS )); then
  echo "== Tests"
  $PY -m pytest -q
fi

echo "== Programmsymbol"
$PY tools/make_icns.py

DEFAULT_IDENTITY="Zeitspur Entwicklung"
if [[ -z "${ZEITSPUR_SIGN_IDENTITY:-}" ]]; then
  TEAM_IDENTITY=$(security find-identity -v -p codesigning | awk '/"Apple Development: /{print $2; exit}')
  if [[ -n "$TEAM_IDENTITY" ]]; then
    export ZEITSPUR_SIGN_IDENTITY="$TEAM_IDENTITY"
  elif security find-identity -p codesigning | grep -q "\"$DEFAULT_IDENTITY\""; then
    export ZEITSPUR_SIGN_IDENTITY="$DEFAULT_IDENTITY"
  fi
fi
VERSION=$($PY -c 'import zeitspur; print(zeitspur.__version__)')
FOKUS=mac/ZeitspurFokus/build/Release/ZeitspurFokus.appex

echo "== Native Oberfläche (SwiftUI)"
# Die SwiftUI-Makros gibt es nur mit Xcode (nicht in den Command Line Tools) - deshalb dessen Werkzeuge, ohne die
# Systemeinstellung (xcode-select) zu ändern. ZEITSPUR_OHNE_NATIV=1 baut ohne (dann zeigt Zeitspur die Webseite).
if [[ -z "${ZEITSPUR_OHNE_NATIV:-}" ]]; then
  XCODE_DEV="${ZEITSPUR_XCODE:-/Applications/Xcode.app/Contents/Developer}"
  [[ -d "$XCODE_DEV" ]] || { echo "Xcode fehlt ($XCODE_DEV) - installieren oder ZEITSPUR_OHNE_NATIV=1 setzen"; exit 1; }
  DEVELOPER_DIR="$XCODE_DEV" swift build -c release --package-path mac/ZeitspurUI
  echo "== Fokusfilter (App-Intents-Erweiterung)"
  rm -rf "$FOKUS"
  DEVELOPER_DIR="$XCODE_DEV" xcodebuild -quiet -project mac/ZeitspurFokus/ZeitspurFokus.xcodeproj \
    -target ZeitspurFokus -configuration Release CODE_SIGNING_ALLOWED=NO \
    SYMROOT="$PWD/mac/ZeitspurFokus/build" MARKETING_VERSION="$VERSION"
else
  rm -f mac/ZeitspurUI/.build/release/libZeitspurUI.dylib
  rm -rf "$FOKUS"
  echo "   übersprungen (ZEITSPUR_OHNE_NATIV, auch kein Fokusfilter)"
fi

echo "== PyInstaller"
$PY -m PyInstaller --noconfirm --clean zeitspur-mac.spec

APP=dist/Zeitspur.app
FOKUS_APP="$APP/Contents/Extensions/ZeitspurFokus.appex"
NATIVE_LIB="$APP/Contents/Frameworks/libZeitspurUI.dylib"
IDENTITY="${ZEITSPUR_SIGN_IDENTITY:--}"
echo "== Signatur (${IDENTITY})"
SIGN=(codesign --force --sign "$IDENTITY")
IDENTITY_LINE=$([[ "$IDENTITY" != "-" ]] && security find-identity -v -p codesigning | grep -F -- "$IDENTITY" || true)
if [[ "$IDENTITY" == "-" ]]; then
  echo "   Hinweis: ad hoc signiert - die Bildschirmaufnahme-Freigabe gilt nur für genau diesen Build."
elif [[ "$IDENTITY_LINE" == *'"Apple Development: '* || "$IDENTITY_LINE" == *'"Developer ID Application: '* ]]; then
  # Hardened Runtime verlangt Apple für die Notarisierung. Auch Entwicklungs-Builds mit Team-Zertifikat laufen so,
  # damit ein Problem damit nicht erst beim Release auffällt. Selbst signierte Zertifikate haben keine Team-ID -
  # damit dürfte Zeitspur seine eigenen Bibliotheken nicht laden, deshalb dort ohne.
  SIGN+=(--options runtime)
  echo "   mit Hardened Runtime"
fi
if (( RELEASE )); then
  SIGN+=(--timestamp)
fi
# Die Debug-Angaben der Swift-Teile enthalten absolute Build-Pfade (Benutzername, Ordnernamen) - die gehören nicht
# in ein weitergegebenes Paket. strip -S entfernt nur sie; die Symbole für Absturzberichte bleiben.
if [[ -f "$NATIVE_LIB" ]]; then
  strip -S "$NATIVE_LIB" 2>/dev/null
fi
"${SIGN[@]}" --deep "$APP"
if [[ -d "$FOKUS" ]]; then
  # Erst nach der Signatur mit --deep einsetzen: Die Erweiterung braucht ihre eigene Berechtigung (Sandbox), die
  # --deep nicht mitnähme.
  mkdir -p "$APP/Contents/Extensions"
  ditto "$FOKUS" "$FOKUS_APP"
  strip -S "$FOKUS_APP/Contents/MacOS/ZeitspurFokus" 2>/dev/null
  "${SIGN[@]}" --entitlements mac/ZeitspurFokus/ZeitspurFokus.entitlements "$FOKUS_APP"
fi
# Zuletzt das äußere Paket (schließt die Erweiterung ein), mit seiner eigenen Berechtigung (mac/Zeitspur.entitlements).
"${SIGN[@]}" --entitlements mac/Zeitspur.entitlements --identifier io.github.tim-schaller.Zeitspur "$APP"
codesign --verify --deep --strict "$APP"
codesign -dv "$APP" 2>&1 | grep -E "Identifier|Authority|Signature|flags" || true

echo "== Prüfung"
"$APP/Contents/MacOS/Zeitspur" --version
/usr/libexec/PlistBuddy -c "Print :LSUIElement" "$APP/Contents/Info.plist" | grep -q true
if [[ -z "${ZEITSPUR_OHNE_NATIV:-}" ]]; then
  [[ -f "$NATIVE_LIB" ]] || { echo "Native Oberfläche fehlt im App-Paket"; exit 1; }
  echo "Native Oberfläche: enthalten"
  [[ -d "$FOKUS_APP/Contents/Resources/Metadata.appintents" ]] || { echo "Fokusfilter fehlt im App-Paket"; exit 1; }
  codesign -d --entitlements - "$FOKUS_APP" 2>/dev/null | grep -q app-sandbox \
    || { echo "Fokusfilter ohne Sandbox signiert"; exit 1; }
  if codesign -dv "$FOKUS_APP" 2>&1 | grep -q "TeamIdentifier=not set"; then
    echo "Fokusfilter: enthalten - ohne Team-ID bekommt er von macOS keine Werte (siehe README, Fokus)"
  else
    echo "Fokusfilter: enthalten"
  fi
fi
# Datenschutz: Kein Pfad aus dem eigenen Heimordner (verrät Benutzername und Ordnernamen) darf im Paket stehen.
LEAKS=$(grep -rlaF -- "$HOME/" "$APP" || true)
if [[ -n "$LEAKS" ]]; then
  echo "Pfade aus dem Heimordner im App-Paket - so nicht weitergeben:"
  echo "$LEAKS"
  exit 1
fi
echo "Datenschutz: keine Pfade aus dem Heimordner im Paket"

if (( ! RELEASE )); then
  echo "Fertig: $APP"
  exit 0
fi

notarize() {  # $1: zip oder dmg - wartet auf Apples Ergebnis; bei Ablehnung mit Apples Begründung
  local out id result
  out=$(xcrun notarytool submit "$1" --keychain-profile "$NOTARY_PROFILE" --wait --timeout 1h --output-format plist)
  id=$(plutil -extract id raw -o - - <<< "$out")
  result=$(plutil -extract status raw -o - - <<< "$out")
  if [[ "$result" != "Accepted" ]]; then
    echo "Apple hat ${1:t} nicht notarisiert (Status: $result):"
    xcrun notarytool log "$id" --keychain-profile "$NOTARY_PROFILE" || true
    exit 1
  fi
  echo "   ${1:t}: notarisiert"
}

echo "== Notarisierung (App)"
ZIP=dist/Zeitspur-notarisierung.zip
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
notarize "$ZIP"
rm -f "$ZIP"
# Den Nachweis ans Paket heften, damit Gatekeeper die App auch ohne Netz als geprüft erkennt.
xcrun stapler staple "$APP"
spctl --assess --type execute -vv "$APP"

echo "== Disk-Image"
DMG="dist/Zeitspur-$VERSION.dmg"
STAGE=$(mktemp -d)
ditto "$APP" "$STAGE/Zeitspur.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -quiet -volname "Zeitspur $VERSION" -srcfolder "$STAGE" -format UDZO "$DMG"
rm -rf "$STAGE"
codesign --force --sign "$IDENTITY" --timestamp "$DMG"
notarize "$DMG"
xcrun stapler staple "$DMG"
spctl --assess --type open --context context:primary-signature -vv "$DMG"
echo "SHA-256: $(shasum -a 256 "$DMG" | cut -d' ' -f1)"
echo "Fertig: $DMG (nicht hochgeladen - veröffentlichen ist ein eigener Schritt)"
