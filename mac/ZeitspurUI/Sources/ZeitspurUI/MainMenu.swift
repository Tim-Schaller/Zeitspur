import AppKit

/// Hauptmenü der App, wie es jede Mac-App hat: Zeitspur, Bearbeiten, Darstellung, Fenster, Hilfe.
/// Befehle ohne festes Ziel laufen über die Responder-Kette (Textfelder, Zeitstrahl-Fenster).
@MainActor
enum MainMenu {
    static func install(settings: Selector, target: AnyObject) {
        let main = NSMenu()

        let app = submenu(main, "Zeitspur")
        app.addItem(withTitle: "Über Zeitspur", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        let prefs = app.addItem(withTitle: "Einstellungen …", action: settings, keyEquivalent: ",")
        prefs.target = target
        app.addItem(.separator())
        app.addItem(withTitle: "Zeitspur ausblenden", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Andere ausblenden", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
            .keyEquivalentModifierMask = [.command, .option]
        app.addItem(withTitle: "Alle einblenden", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Zeitspur beenden", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let edit = submenu(main, "Bearbeiten")
        edit.addItem(withTitle: "Widerrufen", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Wiederholen", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Ausschneiden", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Kopieren", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Einfügen", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Alles auswählen", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Suchen", action: #selector(MainWindowController.focusSearch(_:)), keyEquivalent: "f")

        let view = submenu(main, "Darstellung")
        view.addItem(withTitle: "Seitenleiste ein/aus", action: #selector(NSSplitViewController.toggleSidebar(_:)), keyEquivalent: "s")
            .keyEquivalentModifierMask = [.command, .control]
        view.addItem(withTitle: "Details ein/aus", action: #selector(MainWindowController.toggleDetails(_:)), keyEquivalent: "i")
            .keyEquivalentModifierMask = [.command, .option]
        view.addItem(.separator())
        view.addItem(withTitle: "Vorheriger Tag", action: #selector(MainWindowController.previousDay(_:)),
                     keyEquivalent: String(UnicodeScalar(NSLeftArrowFunctionKey)!))
        view.addItem(withTitle: "Nächster Tag", action: #selector(MainWindowController.nextDay(_:)),
                     keyEquivalent: String(UnicodeScalar(NSRightArrowFunctionKey)!))
        view.addItem(withTitle: "Heute", action: #selector(MainWindowController.goToday(_:)), keyEquivalent: "t")
        view.addItem(.separator())
        view.addItem(withTitle: "Vollbild", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
            .keyEquivalentModifierMask = [.command, .control]

        let window = submenu(main, "Fenster")
        window.addItem(withTitle: "Im Dock ablegen", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        window.addItem(withTitle: "Zoomen", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        window.addItem(.separator())
        window.addItem(withTitle: "Alle nach vorne bringen", action: #selector(NSApplication.arrangeInFront(_:)), keyEquivalent: "")

        let help = submenu(main, "Hilfe")
        NSApp.mainMenu = main
        NSApp.windowsMenu = window
        NSApp.helpMenu = help
    }

    private static func submenu(_ main: NSMenu, _ title: String) -> NSMenu {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        let menu = NSMenu(title: title)
        item.submenu = menu
        main.addItem(item)
        return menu
    }
}
