"""Symbol in der Mac-Menüleiste (NSStatusItem) - Gegenstück zu tray.TrayIcon mit derselben Schnittstelle.

pystray und pywebview wollen am Mac beide den Hauptthread. Deshalb baut Zeitspur das Symbol selbst: Es hängt
sich in die AppKit-Schleife, die pywebview im Hauptthread betreibt; alles, was AppKit anfasst, läuft dort
(AppHelper.callAfter). Menü-Aktionen laufen in eigenen Threads, damit die Oberfläche nie auf die Datenbank wartet.

Energie zuerst: kein animiertes Symbol (unter Windows dreht sich der Ring während der Aufnahme - in der
Menüleiste würde das sechsmal je Sekunde neu zeichnen), kein regelmäßiges Nachfragen. Statuszeilen werden
erst gelesen, wenn jemand das Menü öffnet, und dann im Hintergrund nachgetragen.
"""
from __future__ import annotations

import io
import logging
import subprocess
import threading
import uuid
from typing import TYPE_CHECKING

import objc
from AppKit import (NSApplication, NSBitmapImageRep, NSColor, NSImage, NSImageSymbolConfiguration, NSMenu,
                    NSMenuItem, NSStatusBar, NSVariableStatusItemLength)
from Foundation import NSBundle, NSData, NSObject
from PyObjCTools import AppHelper

from . import autostart, edition, macicons
from .capture import STATE_LABELS, CaptureState

if TYPE_CHECKING:  # pragma: no cover
    from .app import App

log = logging.getLogger(__name__)

ICON_POINTS = 18
NS_ON, NS_OFF = 1, 0
POLICY_REGULAR, POLICY_ACCESSORY = 0, 1


def _on_main(fn, *args) -> None:
    if threading.current_thread() is threading.main_thread():
        fn(*args)
    else:
        AppHelper.callAfter(fn, *args)


# Systemsymbole (SF Symbols) vor den Menüeinträgen - wie in den Menüs von macOS selbst
SYMBOLS = {
    "open": "clock.arrow.circlepath", "settings": "gearshape", "pause": "pause.circle", "resume": "play.circle", "exclude": "eye.slash",
    "delete": "trash", "status": "circle.fill", "stats": "chart.bar", "langdock_line": "network",
    "langdock": "link", "permission": "record.circle", "autostart": "power", "claude": "puzzlepiece.extension",
    "logs": "doc.text.magnifyingglass", "compact": "archivebox", "updates": "arrow.down.circle",
    "quit": "xmark.circle",
}
_glyph_cache: dict[str, object] = {}


def icon_image(glyph: str):
    """Schablonen-Bild für die Menüleiste (macicons) mit 1x- und Retina-Fassung; macOS färbt es selbst ein."""
    if glyph not in _glyph_cache:
        image = NSImage.alloc().initWithSize_((ICON_POINTS, ICON_POINTS))
        for scale in (1, 2):
            buf = io.BytesIO()
            macicons.draw_glyph(glyph, ICON_POINTS * scale).save(buf, "PNG")
            raw = buf.getvalue()
            rep = NSBitmapImageRep.imageRepWithData_(NSData.dataWithBytes_length_(raw, len(raw)))
            rep.setSize_((ICON_POINTS, ICON_POINTS))
            image.addRepresentation_(rep)
        image.setTemplate_(True)
        _glyph_cache[glyph] = image
    return _glyph_cache[glyph]


def symbol(name: str, color: tuple[int, int, int] | None = None):
    """SF-Symbol als Bild für einen Menüeintrag, wahlweise in einer festen Farbe (Statuspunkt)."""
    image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if image is None:
        return None
    if color is not None:
        tint = NSColor.colorWithSRGBRed_green_blue_alpha_(color[0] / 255, color[1] / 255, color[2] / 255, 1.0)
        image = image.imageWithSymbolConfiguration_(NSImageSymbolConfiguration.configurationWithPaletteColors_([tint]))
    return image


def set_dock_visible(visible: bool) -> None:
    """Mit offenem Zeitstrahl wie ein normales Programm (Dock, Cmd-Tab, Menü), sonst nur in der Menüleiste."""
    def apply() -> None:
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(POLICY_REGULAR if visible else POLICY_ACCESSORY)
        if visible:
            app.activateIgnoringOtherApps_(True)

    _on_main(apply)


def bring_to_front(title: str = "Zeitspur") -> None:
    """Das Fenster wirklich nach vorne holen. Seit macOS 14 ignoriert das System den Aufruf, mit dem pywebview
    sich selbst aktiviert (activateIgnoringOtherApps) - das Fenster entstand dann hinter dem gerade aktiven
    Programm, und die Ersteinrichtung blieb unsichtbar. orderFrontRegardless legt es in jedem Fall nach vorne;
    activate() bittet zusätzlich um den Fokus (das erlaubt macOS etwa nach einem Klick in die Menüleiste)."""
    def apply() -> None:
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(POLICY_REGULAR)
        if hasattr(app, "activate"):
            app.activate()
        else:   # pragma: no cover - vor macOS 14
            app.activateIgnoringOtherApps_(True)
        for window in app.windows():
            if str(window.title() or "") == title and window.isVisible():
                window.orderFrontRegardless()
                window.makeKeyWindow()

    _on_main(apply)


def is_bundled() -> bool:
    try:
        return bool(NSBundle.mainBundle().bundleIdentifier())
    except Exception:
        return False


class ZeitspurMenuTarget(NSObject):
    """Ziel der Menü-Aktionen und Delegat des Menüs (menuWillOpen_)."""

    def initWithOwner_(self, owner):
        self = objc.super(ZeitspurMenuTarget, self).init()
        if self is None:
            return None
        self.owner = owner
        return self

    def menuAction_(self, sender):
        self.owner._dispatch(int(sender.tag()))

    def menuWillOpen_(self, menu):
        self.owner._menu_will_open()

    def quitApp_(self, sender):
        self.owner._dispatch_quit()


NS_TERMINATE_NOW = 1


class ZeitspurAppDelegate(NSObject):
    """Ersetzt den App-Delegaten von pywebview. Der fragte vor dem Beenden die Fenster - und Zeitspurs Fenster
    "schließt" nur in die Menüleiste. So hätte Zeitspur das Abmelden und Neustarten des Macs blockiert und
    "Beenden & erneut öffnen" (nach der Freigabe für Bildschirmaufnahmen) ignoriert."""

    def initWithOwner_(self, owner):
        self = objc.super(ZeitspurAppDelegate, self).init()
        if self is None:
            return None
        self.owner = owner
        return self

    def applicationShouldTerminate_(self, sender):
        return self.owner._system_quit()

    def applicationSupportsSecureRestorableState_(self, app):
        return True


class MenuBarIcon:
    def __init__(self, app: "App"):
        self.app = app
        self.ready = threading.Event()
        self._stopped = threading.Event()
        self._item = None
        self._menu = None
        self._target = None
        self._delegate = None
        self._glyph = None
        self._pending_glyph = "rest"     # Zustand, der vor dem Anlegen des Symbols gemeldet wurde
        self._title = "Zeitspur – startet …"
        self._items: dict[str, object] = {}
        self._actions: dict[int, callable] = {}
        self._lines = {"status": "Status: startet …", "stats": "Datenbank noch nicht geöffnet", "langdock": ""}
        self._refreshing = threading.Lock()
        self._notify_ready = False

    # ---- Aufbau (Hauptthread) --------------------------------------------
    def run(self) -> None:
        """Blockiert bis stop() - wie pystray.Icon.run; das Symbol selbst entsteht im Hauptthread."""
        AppHelper.callAfter(self._setup)
        self._stopped.wait()

    def _setup(self) -> None:
        try:
            self._target = ZeitspurMenuTarget.alloc().initWithOwner_(self)
            self._item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
            self._item.button().setToolTip_(self._title)
            self._menu = self._build_menu()
            self._menu.setDelegate_(self._target)
            self._item.setMenu_(self._menu)
            self._set_icon(self._pending_glyph)
            self._localize_main_menu()
            self._delegate = ZeitspurAppDelegate.alloc().initWithOwner_(self)
            NSApplication.sharedApplication().setDelegate_(self._delegate)
            NSApplication.sharedApplication().setActivationPolicy_(
                POLICY_REGULAR if getattr(self.app, "_visible", False) else POLICY_ACCESSORY)
            log.info("Menüleisten-Symbol angelegt (sichtbar: %s)", bool(self._item.isVisible()))
        except Exception:
            log.exception("Menüleisten-Symbol ließ sich nicht anlegen")
        finally:
            self.ready.set()

    def _add(self, menu, title: str, action=None, *, key: str | None = None, enabled: bool = True,
             icon: str | None = None):
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "menuAction:" if action else None, "")
        image = symbol(SYMBOLS[icon]) if icon else None
        if image is not None:
            item.setImage_(image)
        if action is not None:
            tag = len(self._actions) + 1
            self._actions[tag] = action
            item.setTag_(tag)
            item.setTarget_(self._target)
        item.setEnabled_(enabled and action is not None)
        menu.addItem_(item)
        if key:
            self._items[key] = item
        return item

    def _build_menu(self):
        app = self.app
        menu = NSMenu.alloc().initWithTitle_("Zeitspur")
        menu.setAutoenablesItems_(False)
        # Status oben, mit farbigem Punkt; ein Klick darauf öffnet den Zeitstrahl
        self._add(menu, self._lines["status"], app.show_window, key="status")
        self._add(menu, self._lines["stats"], app.show_window, key="stats", icon="stats")
        self._add(menu, "Langdock", key="langdock_line", enabled=False, icon="langdock_line")
        menu.addItem_(NSMenuItem.separatorItem())
        self._add(menu, "Zeitstrahl öffnen", app.show_window, icon="open")
        self._add(menu, "Einstellungen …", app.open_settings, icon="settings")
        self._add(menu, "Aufnahme pausieren", app.toggle_paused, key="pause", icon="pause")
        self._add(menu, "Aktuelle App ausschließen", self._exclude_current, icon="exclude")
        self._add(menu, "Letzte 15 Minuten löschen", self._delete_recent, icon="delete")
        self._add(menu, "Bildschirmaufnahme erlauben …", self._request_permission, key="permission", icon="permission")
        menu.addItem_(NSMenuItem.separatorItem())
        self._add(menu, "Langdock-Zugang", app.toggle_langdock, key="langdock", icon="langdock")
        self._add(menu, "Beim Anmelden starten", self._toggle_autostart, key="autostart", icon="autostart")
        self._add(menu, "In Claude Desktop eintragen …", self._register_claude, icon="claude")
        self._add(menu, "Protokolle öffnen", app.open_logs, icon="logs")
        self._add(menu, "Datenbank komprimieren", self._compact, icon="compact")
        updates = self._add(menu, "Nach Updates suchen", app.check_updates, icon="updates")
        updates.setHidden_(not edition.UPDATE_CHANNEL)
        menu.addItem_(NSMenuItem.separatorItem())
        self._add(menu, "Zeitspur beenden", app.request_quit, icon="quit")
        self._apply_cheap_state()
        return menu

    def _localize_main_menu(self) -> None:
        """Das App-Menü von pywebview auf Deutsch und "Beenden" wirklich beenden lassen (sonst versteckte es nur
        das Fenster, weil Schließen bei Zeitspur das Fenster in die Menüleiste legt)."""
        main = NSApplication.sharedApplication().mainMenu()
        if main is None:
            return
        titles = {"orderFrontStandardAboutPanel:": "Über Zeitspur", "hide:": "Zeitspur ausblenden",
                  "hideOtherApplications:": "Andere ausblenden", "unhideAllApplications:": "Alle einblenden",
                  "terminate:": "Zeitspur beenden"}
        for top in main.itemArray():
            sub = top.submenu()
            if sub is None:
                continue
            for item in sub.itemArray():
                action = item.action()
                name = action.decode() if isinstance(action, bytes) else str(action or "")
                if name in titles:
                    item.setTitle_(titles[name])
                if name == "terminate:":
                    item.setTarget_(self._target)
                    item.setAction_("quitApp:")

    # ---- Zustand ---------------------------------------------------------
    def _set_icon(self, glyph: str) -> None:
        self._pending_glyph = glyph
        if glyph == self._glyph or self._item is None:
            return
        self._glyph = glyph
        self._item.button().setImage_(icon_image(glyph))
        status = self._items.get("status")
        if status is not None:
            status.setImage_(symbol(SYMBOLS["status"], macicons.GLYPH_COLORS[glyph]))

    def update_state(self, state: CaptureState, detail: str = "") -> None:
        label = STATE_LABELS.get(state, state.value)
        if detail and state in (CaptureState.EXCLUDED, CaptureState.RECORDING, CaptureState.GAME,
                                CaptureState.FOCUS):
            label = f"{label}: {detail}"
        glyph = macicons.glyph_for(state)
        self._title = f"Zeitspur – {label}"

        def apply() -> None:
            self._set_icon(glyph)       # ein ruhiges Standbild - auch während der Aufnahme
            if self._item is not None:
                self._item.button().setToolTip_(self._title)

        _on_main(apply)

    def refresh_menu(self) -> None:
        """Wie TrayIcon.refresh_menu: kehrt sofort zurück. Gelesen wird erst beim nächsten Öffnen des Menüs."""
        _on_main(self._apply_cheap_state)

    def _apply_cheap_state(self) -> None:
        """Haken und Sichtbarkeit - alles ohne Datenbank, deshalb direkt im Hauptthread."""
        items = self._items
        if not items:
            return
        try:
            paused = bool(self.app.is_paused())
            items["pause"].setTitle_("Aufnahme fortsetzen" if paused else "Aufnahme pausieren")
            image = symbol(SYMBOLS["resume" if paused else "pause"])
            if image is not None:
                items["pause"].setImage_(image)
            installed = bool(self.app.langdock_installed())
            items["langdock"].setHidden_(not installed)
            items["langdock_line"].setHidden_(not installed)
            if installed:
                items["langdock"].setState_(NS_ON if self.app.langdock_active() else NS_OFF)
            items["autostart"].setState_(NS_ON if autostart.is_enabled() else NS_OFF)
            from . import winutil

            items["permission"].setHidden_(bool(winutil.screen_capture_allowed()))
            items["status"].setTitle_(self._lines["status"])
            items["stats"].setTitle_(self._lines["stats"])
            items["langdock_line"].setTitle_(self._lines["langdock"] or "Langdock")
        except Exception:
            log.debug("Menüzustand nicht aktualisierbar", exc_info=True)

    def _menu_will_open(self) -> None:
        self._apply_cheap_state()
        threading.Thread(target=self._refresh_lines, name="menubar-status", daemon=True).start()

    def _refresh_lines(self) -> None:
        """Statuszeilen lesen (Datenbank) - im Hintergrund, nur wenn das Menü gerade aufgeht."""
        if not self._refreshing.acquire(blocking=False):
            return
        try:
            self._lines["status"] = self._status_line()
            self._lines["stats"] = self._stats_line()
            try:
                self._lines["langdock"] = self.app.langdock_status_line()
            except Exception:
                self._lines["langdock"] = "Langdock: unbekannt"
        finally:
            self._refreshing.release()
        _on_main(self._apply_cheap_state)

    def _status_line(self) -> str:
        try:
            st = self.app.status_summary()
        except Exception:
            return "Status: unbekannt"
        text = f"Status: {st['label']}"
        if st.get("detail") and st["state"] in (CaptureState.EXCLUDED.value, CaptureState.RECORDING.value,
                                                CaptureState.GAME.value, CaptureState.FOCUS.value):
            text += f" ({st['detail']})"
        return text

    def _stats_line(self) -> str:
        try:
            st = self.app.status_summary()
        except Exception:
            return "Keine Statistik verfügbar"
        if not st.get("ready"):
            return "Datenbank noch nicht geöffnet"
        return (f"Heute {st['entries_today']} Einträge · DB {st['db_size_mb']:.0f} MB"
                f" · OCR offen {st['pending_ocr']}")

    # ---- Aktionen --------------------------------------------------------
    def _dispatch(self, tag: int) -> None:
        action = self._actions.get(tag)
        if action is None:
            return

        def run() -> None:
            try:
                action()
            except Exception:
                log.exception("Menüaktion fehlgeschlagen")
            _on_main(self._apply_cheap_state)

        threading.Thread(target=run, name="menubar-action", daemon=True).start()

    def _dispatch_quit(self) -> None:
        threading.Thread(target=self.app.request_quit, name="menubar-quit", daemon=True).start()

    def _system_quit(self) -> int:
        """macOS will Zeitspur beenden (Abmelden, Neustart, "Beenden & erneut öffnen"): sauber herunterfahren -
        Aufnahme beenden, Puffer schreiben, Datenbank schließen - und dann wirklich beenden."""
        if getattr(self.app, "quitting", False):
            log.info("Zeitspur wird beendet")      # selbst angestoßen (Menü, Signal) - nicht vom System
        else:
            log.info("macOS beendet Zeitspur (Abmelden, Neustart oder „Beenden & erneut öffnen“)")
        try:
            self.app.shutdown()
        except Exception:
            log.exception("Herunterfahren fehlgeschlagen")
        for handler in logging.getLogger().handlers:
            try:
                handler.flush()
            except Exception:
                pass
        return NS_TERMINATE_NOW

    def _exclude_current(self) -> None:
        name = self.app.exclude_current_app()
        self.notify(f"„{name}“ wird ab jetzt nicht mehr aufgenommen." if name else "Kein Vordergrundfenster erkannt.")

    def _delete_recent(self) -> None:
        deleted = self.app.delete_recent(15)
        self.notify(f"{deleted} Einträge der letzten 15 Minuten gelöscht.")

    def _compact(self) -> None:
        self.notify(self.app.compact_database())

    def _toggle_autostart(self) -> None:
        enabled = autostart.set_enabled(not autostart.is_enabled())
        self.notify("Zeitspur startet ab jetzt automatisch beim Anmelden."
                    if enabled else "Automatischer Start beim Anmelden ist ausgeschaltet.")

    def _register_claude(self) -> None:
        """Zeitspur als MCP-Server in Claude Desktop eintragen (unter Windows erledigt das der Installer).
        Claude Desktop muss dafür beendet sein - Zeitspur beendet es nie selbst."""
        from . import mcp_server, winutil

        while mcp_server.claude_desktop_running():
            if winutil.message_box(mcp_server.CLAUDE_RUNNING_TEXT_MAC + "\n\nDanach auf „Wiederholen“ klicken.",
                                   flags=mcp_server.MB_RETRYCANCEL_WARNING) != mcp_server.IDRETRY:
                return
        try:
            paths = mcp_server.register_claude_desktop()
        except (OSError, ValueError) as e:
            log.error("Registrierung in Claude Desktop fehlgeschlagen: %s", e)
            winutil.message_box(f"Zeitspur konnte nicht in Claude Desktop eingetragen werden:\n\n{e}",
                                flags=mcp_server.MB_ICONERROR)
            return
        log.info("Claude-Desktop-Konfiguration aktualisiert: %s", ", ".join(str(p) for p in paths))
        winutil.message_box("Zeitspur wurde in Claude Desktop eingetragen:\n\n" + "\n".join(str(p) for p in paths)
                            + "\n\nClaude Desktop jetzt wieder starten – dann steht Zeitspur dort bereit.")

    def _request_permission(self) -> None:
        from . import winutil

        winutil.open_screen_capture_settings()

    # ---- Mitteilungen ----------------------------------------------------
    def notify(self, message: str, title: str = "Zeitspur") -> None:
        try:
            if is_bundled():
                self._notify_center(message, title)
            else:   # aus dem Quelltext gestartet: ohne App-Paket gibt es keine eigenen Mitteilungen
                from . import macutil

                subprocess.Popen(macutil.osascript_command("display notification (item 1 of argv) "
                                                           "with title (item 2 of argv)", message, title),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            log.debug("Mitteilung fehlgeschlagen", exc_info=True)

    def _notify_center(self, message: str, title: str) -> None:
        import UserNotifications as UN

        center = UN.UNUserNotificationCenter.currentNotificationCenter()
        if not self._notify_ready:
            center.requestAuthorizationWithOptions_completionHandler_(
                UN.UNAuthorizationOptionAlert, lambda granted, error: None)
            self._notify_ready = True
        content = UN.UNMutableNotificationContent.alloc().init()
        content.setTitle_(title)
        content.setBody_(message)
        request = UN.UNNotificationRequest.requestWithIdentifier_content_trigger_(str(uuid.uuid4()), content, None)
        center.addNotificationRequest_withCompletionHandler_(request, None)

    # ---- Ende ------------------------------------------------------------
    def stop(self) -> None:
        def remove() -> None:
            if self._item is not None:
                NSStatusBar.systemStatusBar().removeStatusItem_(self._item)
                self._item = None

        try:
            _on_main(remove)
        except Exception:
            log.debug("Menüleisten-Symbol nicht entfernbar", exc_info=True)
        self._stopped.set()
