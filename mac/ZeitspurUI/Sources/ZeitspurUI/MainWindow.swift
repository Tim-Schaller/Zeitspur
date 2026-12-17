import AppKit
import Observation
import SwiftUI

/// Das Zeitstrahl-Fenster, gebaut wie Finder oder Mail: NSSplitViewController mit Seitenleiste, Inhalt und
/// Inspector, darüber eine echte NSToolbar. So zeichnet macOS selbst das Liquid Glass (Kapseln in der
/// Symbolleiste, schwebende Seitenleiste, Inhalt läuft unter dem Glas durch). Die Inhalte sind SwiftUI.
@MainActor
final class MainWindowController: NSWindowController, NSToolbarDelegate, NSSearchFieldDelegate, NSWindowDelegate,
    NSMenuItemValidation {
    let store: TimelineStore
    private let split = NSSplitViewController()
    private var inspectorItem: NSSplitViewItem!
    private weak var dayControl: NSSegmentedControl?
    private weak var pauseItem: NSToolbarItem?
    private weak var searchItem: NSSearchToolbarItem?
    var onHide: (() -> Void)?
    private var handledInspectorRequests = 0
    var onVisibilityChange: ((Bool) -> Void)?

    private enum ID {
        static let day = NSToolbarItem.Identifier("zeitspur.tag")
        static let pause = NSToolbarItem.Identifier("zeitspur.pause")
        static let more = NSToolbarItem.Identifier("zeitspur.mehr")
        static let plugins = NSToolbarItem.Identifier("zeitspur.plugins")
        static let search = NSToolbarItem.Identifier("zeitspur.suche")
    }

    init(store: TimelineStore) {
        self.store = store
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 820),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                              backing: .buffered, defer: false)
        super.init(window: window)

        let sidebar = NSSplitViewItem(sidebarWithViewController: Self.host(SidebarView(store: store)))
        sidebar.minimumThickness = 200
        sidebar.maximumThickness = 320
        let content = NSSplitViewItem(viewController: Self.host(MainPane(store: store)))
        content.minimumThickness = 520
        inspectorItem = NSSplitViewItem(inspectorWithViewController: Self.host(EntryInspector(store: store)))
        inspectorItem.minimumThickness = 300
        inspectorItem.maximumThickness = 560
        for item in [sidebar, content, inspectorItem!] {
            item.automaticallyAdjustsSafeAreaInsets = true   // Platz unter dem Glas der Symbolleiste genau einmal
        }
        split.splitViewItems = [sidebar, content, inspectorItem]
        split.splitView.autosaveName = "ZeitspurSpalten"

        window.contentViewController = split
        window.title = "Zeitspur"
        window.toolbarStyle = .unified
        window.titlebarSeparatorStyle = .none     // Tahoe: Inhalt läuft unter das Glas, keine harte Kante
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.minSize = NSSize(width: 960, height: 560)
        let toolbar = NSToolbar(identifier: "ZeitspurZeitstrahl")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        toolbar.allowsUserCustomization = false
        window.toolbar = toolbar
        window.setContentSize(NSSize(width: 1280, height: 820))
        if !window.setFrameUsingName("ZeitspurZeitstrahl") || window.frame.height < window.minSize.height {
            window.setContentSize(NSSize(width: 1280, height: 820))
            window.center()
        }
        window.setFrameAutosaveName("ZeitspurZeitstrahl")
        store.titlebarHeight = max(28, window.frame.height - window.contentLayoutRect.height)
        observeStore()
    }

    /// SwiftUI-Inhalt für eine Spalte - ohne dass er die Fenstergröße bestimmt (das tut das Fenster selbst).
    private static func host<V: View>(_ view: V) -> NSViewController {
        let controller = NSHostingController(rootView: view)
        controller.sizingOptions = []
        return controller
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("nicht benutzt") }

    // MARK: Zustand -> Fensterrahmen

    /// Titel, Untertitel und Knöpfe folgen dem Store (Observation statt Takt).
    private func observeStore() {
        withObservationTracking {
            updateChrome()
        } onChange: { [weak self] in
            DispatchQueue.main.async { self?.observeStore() }
        }
    }

    private func updateChrome() {
        guard let window else { return }
        window.title = TimelineStore.title(for: store.dayKey)
        window.subtitle = store.subtitle
        dayControl?.setEnabled(!store.isToday, forSegment: 1)
        dayControl?.setEnabled(!store.isToday, forSegment: 2)
        let paused = store.state?.paused == true
        pauseItem?.image = NSImage(systemSymbolName: paused ? "play.fill" : "pause.fill", accessibilityDescription: nil)
        pauseItem?.label = paused ? "Fortsetzen" : "Pause"
        pauseItem?.toolTip = paused ? "Aufnahme fortsetzen" : "Aufnahme pausieren"
        pauseItem?.isEnabled = store.state?.ready == true
        if store.inspectorRequests != handledInspectorRequests {
            handledInspectorRequests = store.inspectorRequests
            if inspectorItem.isCollapsed { inspectorItem.animator().isCollapsed = false }
        }
        if let field = searchItem?.searchField, field.stringValue != store.query, !store.query.isEmpty || field.currentEditor() == nil {
            field.stringValue = store.query
        }
    }

    // MARK: Symbolleiste

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [.toggleSidebar, .sidebarTrackingSeparator, ID.day, .flexibleSpace, ID.pause, ID.plugins, ID.more, ID.search,
         .toggleInspector]
    }

    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        toolbarDefaultItemIdentifiers(toolbar)
    }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        switch id {
        case ID.day:
            let control = NSSegmentedControl(labels: ["", "Heute", ""], trackingMode: .momentary,
                                             target: self, action: #selector(dayClicked(_:)))
            control.setImage(NSImage(systemSymbolName: "chevron.left", accessibilityDescription: "Vorheriger Tag"), forSegment: 0)
            control.setImage(NSImage(systemSymbolName: "chevron.right", accessibilityDescription: "Nächster Tag"), forSegment: 2)
            control.setToolTip("Vorheriger Tag (⌘ ←)", forSegment: 0)
            control.setToolTip("Zu heute springen (⌘ T)", forSegment: 1)
            control.setToolTip("Nächster Tag (⌘ →)", forSegment: 2)
            control.segmentStyle = .separated
            let item = NSToolbarItem(itemIdentifier: id)
            item.view = control
            item.label = "Tag"
            dayControl = control
            return item
        case ID.pause:
            let item = NSToolbarItem(itemIdentifier: id)
            item.image = NSImage(systemSymbolName: "pause.fill", accessibilityDescription: nil)
            item.label = "Pause"
            item.target = self
            item.action = #selector(pauseClicked)
            item.isBordered = true
            pauseItem = item
            return item
        case ID.plugins:
            let item = NSToolbarItem(itemIdentifier: id)
            item.image = NSImage(systemSymbolName: "puzzlepiece.extension", accessibilityDescription: "Plugins")
            item.label = "Plugins"
            item.toolTip = "Plugins: Termine, Gespräche, Orte, Verlauf …"
            item.target = self
            item.action = #selector(openPlugins)
            item.isBordered = true
            return item
        case ID.more:
            let item = NSMenuToolbarItem(itemIdentifier: id)
            item.image = NSImage(systemSymbolName: "ellipsis", accessibilityDescription: "Mehr")
            item.label = "Mehr"
            item.toolTip = "Plugins und Einstellungen"
            item.showsIndicator = false
            let menu = NSMenu()
            menu.addItem(withTitle: "Plugins …", action: #selector(openPlugins), keyEquivalent: "").target = self
            let settings = menu.addItem(withTitle: "Einstellungen …", action: #selector(openSettings), keyEquivalent: ",")
            settings.target = self
            item.menu = menu
            return item
        case ID.search:
            let item = NSSearchToolbarItem(itemIdentifier: id)
            item.searchField.placeholderString = "Bildschirmtext und Fenstertitel"
            item.searchField.delegate = self
            item.preferredWidthForSearchField = 260
            searchItem = item
            return item
        default:
            return nil
        }
    }

    @objc private func dayClicked(_ sender: NSSegmentedControl) {
        switch sender.selectedSegment {
        case 0: store.shiftDay(by: -1)
        case 1: store.goToday()
        default: store.shiftDay(by: 1)
        }
    }

    @objc private func pauseClicked() {
        Task { await store.togglePause() }
    }

    @objc private func openPlugins() { ZSUIController.shared.showPlugins() }
    @objc private func openSettings() { ZSUIController.shared.showSettings() }

    func controlTextDidChange(_ obj: Notification) {
        guard let field = obj.object as? NSSearchField else { return }
        store.query = field.stringValue
        store.runSearch()
    }

    // MARK: Fenster

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        onHide?()           // Schließen legt Zeitspur in die Menüleiste zurück, die Aufnahme läuft weiter
        return false
    }

    func windowDidBecomeKey(_ notification: Notification) {
        Task { await store.refreshLight() }
    }

    func windowDidChangeOcclusionState(_ notification: Notification) {
        onVisibilityChange?(window?.occlusionState.contains(.visible) == true)
    }

    // MARK: Menübefehle (Hauptmenü "Darstellung"; über die Responder-Kette, solange dieses Fenster vorn ist)

    @objc func previousDay(_ sender: Any?) { store.shiftDay(by: -1) }
    @objc func nextDay(_ sender: Any?) { store.shiftDay(by: 1) }
    @objc func goToday(_ sender: Any?) { store.goToday() }
    @objc func focusSearch(_ sender: Any?) { window?.makeFirstResponder(searchItem?.searchField) }
    @objc func toggleDetails(_ sender: Any?) {
        inspectorItem.animator().isCollapsed.toggle()
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        switch item.action {
        case #selector(nextDay(_:)), #selector(goToday(_:)): return !store.isToday
        default: return true
        }
    }
}
