import AppKit
import SwiftUI

/// Einstieg für Python (zeitspur/macnative.py). Python besitzt die App (NSApplication, Menüleiste); diese Klasse
/// baut und verwaltet nur das Zeitstrahl-Fenster. Alle Aufrufe im Hauptthread.
///
/// Rückmeldungen an Python laufen über dieselbe Brücke wie die Daten: `ui_event` mit "shown" / "hidden".
@MainActor
@objc(ZSUIController)
public final class ZSUIController: NSObject {
    @objc public static let shared = ZSUIController()

    private var backend: Backend?
    private var store: TimelineStore?
    private var controller: MainWindowController?
    private var settings: SettingsWindowController?
    private var pluginsWindow: PluginsWindowController?
    private var setup: SetupWindowController?
    private var refreshTask: Task<Void, Never>?

    /// Hauptmenü der App (Zeitspur, Bearbeiten, Darstellung, Fenster, Hilfe) - wenn Zeitspur ohne pywebview läuft.
    @objc public func installMainMenu() {
        MainMenu.install(settings: #selector(openSettingsFromMenu(_:)), target: self)
    }

    @objc private func openSettingsFromMenu(_ sender: Any?) { showSettings() }

    /// Python übergibt das Objekt mit `callJSON:args:`.
    @objc public func configure(withBackend target: NSObject) {
        backend = Backend(target: target)
    }

    @objc public var isTimelineVisible: Bool {
        controller?.window?.isVisible ?? false
    }

    @objc public func showTimeline() {
        guard let backend else { return }
        if controller == nil {
            let store = TimelineStore(backend: backend)
            let controller = MainWindowController(store: store)
            controller.onHide = { [weak self] in self?.hideTimeline() }
            controller.onVisibilityChange = { [weak self] visible in
                if visible {
                    Task { await self?.store?.refreshLight() }
                    self?.startRefreshing()
                } else {
                    self?.stopRefreshing()      // verdeckt, im Dock, Bildschirm aus: gar nichts tun
                }
            }
            self.store = store
            self.controller = controller
        }
        guard let window = controller?.window else { return }
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        NSApp.activate()
        notify("shown")
        Task { await store?.refreshAll() }
        startRefreshing()
    }

    /// Einstellungsfenster (nativ). Python ruft es auch aus der Menüleiste auf.
    @objc public func showSettings() {
        guard let backend else { return }
        if settings == nil { settings = SettingsWindowController(backend: backend) }
        NSApp.setActivationPolicy(.regular)
        settings?.present()
    }

    /// Ersteinrichtung (nativ). Danach erscheint der Zeitstrahl.
    @objc public func showSetup() {
        guard let backend else { return }
        if setup == nil {
            setup = SetupWindowController(backend: backend) { [weak self] in
                self?.setup = nil
                self?.showTimeline()
            }
        }
        setup?.present()
    }

    /// Plugin-Fenster (nativ).
    @objc public func showPlugins() {
        showPlugins(selecting: nil)
    }

    func showPlugins(selecting id: String?) {
        guard let backend else { return }
        if pluginsWindow == nil {
            pluginsWindow = PluginsWindowController(backend: backend)
            pluginsWindow?.onChange = { [weak self] in Task { await self?.store?.refreshAll() } }
        }
        NSApp.setActivationPolicy(.regular)
        pluginsWindow?.present(selecting: id)
    }

    @objc public func hideTimeline() {
        controller?.window?.orderOut(nil)
        stopRefreshing()
        notify("hidden")
    }

    /// Python meldet: Aufnahmezustand oder Daten haben sich geändert. Nur bei sichtbarem Fenster nachladen.
    @objc public func stateDidChange() {
        guard isTimelineVisible, controller?.window?.occlusionState.contains(.visible) == true else { return }
        Task { await store?.refreshLight() }
    }

    /// Einmal pro Minute auffrischen - nur solange das Fenster zu sehen ist.
    private func startRefreshing() {
        guard refreshTask == nil else { return }
        refreshTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(60), tolerance: .seconds(10))
                guard !Task.isCancelled, let self else { return }
                await self.store?.refreshLight()
            }
        }
    }

    private func stopRefreshing() {
        refreshTask?.cancel()
        refreshTask = nil
    }

    private func notify(_ event: String) {
        guard let backend else { return }
        Task { try? await backend.send("ui_event", [event]) }
    }
}
