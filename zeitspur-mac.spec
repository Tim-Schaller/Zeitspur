# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller-Spec für Zeitspur am Mac (Zeitspur.app). Gegenstück zu zeitspur.spec (Windows).

Ein App-Paket ohne Dock-Symbol (LSUIElement): Zeitspur lebt in der Menüleiste und zeigt sich im Dock nur, solange
der Zeitstrahl offen ist. Dieselbe Programmdatei arbeitet mit --mcp als MCP-Server für Claude.

Aufruf über build_mac.sh (baut, signiert, prüft). Direkt:
  .venv/bin/python -m PyInstaller --noconfirm --clean zeitspur-mac.spec
Ergebnis: dist/Zeitspur.app
Signiert wird mit ZEITSPUR_SIGN_IDENTITY (Name eines Codesignatur-Zertifikats im Schlüsselbund), sonst ad hoc.
"""
import os
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)
UI = ROOT / "zeitspur" / "timeline_ui"
ICON = ROOT / "assets" / "zeitspur.icns"
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "zeitspur" / "__init__.py").read_text(encoding="utf-8"))[1]
BUNDLE_ID = "io.github.tim-schaller.Zeitspur"      # wie zeitspur/macautostart.py
SIGN_IDENTITY = os.environ.get("ZEITSPUR_SIGN_IDENTITY") or None

# Native Oberfläche (SwiftUI, mac/ZeitspurUI - build_mac.sh baut sie vorher). Fehlt sie, zeigt Zeitspur die Webseite.
NATIVE_UI = ROOT / "mac" / "ZeitspurUI" / ".build" / "release" / "libZeitspurUI.dylib"
native_binaries = [(str(NATIVE_UI), ".")] if NATIVE_UI.exists() else []

ui_datas = [(str(UI / name), "zeitspur/timeline_ui") for name in ("index.html", "style.css", "app.js")]
ui_datas += [(str(UI / "vendor" / n), "zeitspur/timeline_ui/vendor") for n in ("leaflet.js", "leaflet.css")]
mcp_datas = (collect_data_files("mcp") + collect_data_files("mcp_types") + collect_data_files("jsonschema")
             + collect_data_files("jsonschema_specifications") + collect_data_files("referencing"))
mcp_hidden = ["anyio._backends._asyncio", "pydantic_core", "mcp.server.mcpserver"] \
    + collect_submodules("mcp.server") + collect_submodules("mcp_types")
mac_hidden = ["zeitspur." + m for m in ("macutil", "maccapture", "macocr", "macmenubar", "mackeychain", "macbrowsers",
                                        "macwebview", "macicons", "macnative", "macgames", "macfocus",
                                        "macautostart", "mcp_server", "events_sync", "teams", "updater")] \
    + ["webview.platforms.cocoa", "PyObjCTools.AppHelper", "objc", "Foundation", "AppKit", "Quartz", "Security",
       "Vision", "ScreenCaptureKit", "CoreMedia", "UserNotifications", "WebKit", "pystray._darwin",
       "sqlcipher3.dbapi2", "PIL._webp", "cryptography.hazmat.primitives.asymmetric.ed25519",
       "cryptography.hazmat.primitives.ciphers.aead"]
plugin_hidden = ["zeitspur." + m for m in ("credentials", "httpclient", "ics_calendar", "git_commits",
                                           "github_activity", "dawarich", "location", "langdock_relay")] \
    + ["recurring_ical_events", "x_wr_timezone", "dateutil.rrule", "tzdata"] \
    + collect_submodules("icalendar") + collect_submodules("websockets")
plugin_datas = collect_data_files("tzdata") + collect_data_files("icalendar")
excludes = ["tkinter", "matplotlib", "numpy", "scipy", "pandas", "PyQt5", "PyQt6", "PySide2", "PySide6", "gi",
            "cefpython3", "IPython", "jupyter", "notebook", "pytest", "PyInstaller", "icalendar.tests",
            # Windows-Teile: unter macOS nie geladen
            "mss", "clr", "clr_loader", "pythonnet", "win32api", "win32con", "win32gui", "win32com", "pythoncom",
            "pywintypes", "webview.platforms.winforms", "webview.platforms.edgechromium"]

a = Analysis(
    [str(ROOT / "launchers" / "service_entry.py")],
    pathex=[str(ROOT)],
    binaries=native_binaries,
    datas=ui_datas + mcp_datas + plugin_datas,
    hiddenimports=mac_hidden + mcp_hidden + plugin_hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Zeitspur",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    argv_emulation=False,
    target_arch="arm64",
    codesign_identity=SIGN_IDENTITY,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Zeitspur")
app = BUNDLE(
    coll,
    name="Zeitspur.app",
    icon=str(ICON) if ICON.exists() else None,
    bundle_identifier=BUNDLE_ID,
    version=VERSION,
    codesign_identity=SIGN_IDENTITY,
    info_plist={
        "CFBundleName": "Zeitspur",
        "CFBundleDisplayName": "Zeitspur",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSUIElement": True,                       # kein Dock-Symbol: Zeitspur lebt in der Menüleiste
        # ScreenCaptureKit-Bildschirmfotos (SCScreenshotManager). Die native Oberfläche braucht macOS 26 - davor
        # lädt sie nicht, und Zeitspur zeigt die Webseite.
        "LSMinimumSystemVersion": "14.0",
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,   # nie die starke Grafikkarte wecken
        "NSHumanReadableCopyright": "Zeitspur – verschlüsselter Aktivitätsverlauf",
        # Rückfrage "Zeitspur möchte <Browser> steuern": nur um private Fenster zu erkennen (macbrowsers.py)
        "NSAppleEventsUsageDescription": "Zeitspur fragt Ihren Browser nur, welche Fenster privat sind, damit es "
                                         "diese Fenster schwärzen und ihren Titel nicht speichern kann.",
        # Plugin "Kalender (macOS)" (maccalendar.py) - ohne diesen Text beendet macOS jeden Kalender-Zugriff
        "NSCalendarsFullAccessUsageDescription": "Zeitspur zeigt Ihre Termine im Zeitstrahl neben Ihrer "
                                                 "Bildschirmarbeit. Die Termine bleiben verschlüsselt auf diesem Mac.",
        # Plugins "Mac-Standort" und "WLAN-Netze" (maclocation.py, macwifi.py): ohne Standort-Freigabe gibt macOS
        # auch den Namen des WLANs nicht heraus
        "NSLocationUsageDescription": "Zeitspur zeigt im Zeitstrahl, wo Sie waren – anhand des Standorts und des "
                                      "verbundenen WLANs. Die Daten bleiben verschlüsselt auf diesem Mac.",
        "NSLocationWhenInUseUsageDescription": "Zeitspur zeigt im Zeitstrahl, wo Sie waren – anhand des Standorts "
                                               "und des verbundenen WLANs. Die Daten bleiben verschlüsselt auf "
                                               "diesem Mac.",
    },
)
