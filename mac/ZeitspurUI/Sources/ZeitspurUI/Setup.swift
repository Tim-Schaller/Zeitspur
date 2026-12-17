import AppKit
import Observation
import SwiftUI

/// Ersteinrichtung als Assistent wie bei macOS selbst: Willkommen, Grundeinstellungen, Plugins, Fertig.
/// Am Ende Bridge complete_setup (legt Schlüssel und Datenbank an); danach erscheint der Zeitstrahl, und macOS
/// fragt nach der Freigabe für Bildschirmaufnahmen.
@MainActor @Observable
final class SetupStore {
    let backend: Backend
    var page = 0
    var values: [String: JSONValue] = [:]
    var plugins: [PluginInfo] = []
    var picks: Set<String> = []
    var error: String?
    var busy = false
    var onDone: (() -> Void)?

    init(backend: Backend) {
        self.backend = backend
    }

    func load() async {
        values = (try? await backend.call("get_config", as: [String: JSONValue].self)) ?? [:]
        plugins = (try? await backend.call("list_plugins", as: [PluginInfo].self)) ?? []
    }

    func finish() async {
        busy = true
        error = nil
        var form: [String: Any] = [:]
        for key in ["retention_days", "capture_interval_seconds", "autostart", "db_path"] {
            if let value = values[key] { form[key] = value.any }
        }
        form["installed_plugins"] = Array(picks)
        do {
            let info = try await backend.call("complete_setup", [form], as: [String: JSONValue].self)
            busy = false
            if case .bool(true)? = info["ok"] {
                onDone?()
            } else {
                error = "Die Datenbank konnte nicht angelegt werden – Einzelheiten stehen im Protokoll."
            }
        } catch {
            busy = false
            self.error = error.localizedDescription
        }
    }
}

struct SetupView: View {
    @Bindable var store: SetupStore
    private let pages = 4

    var body: some View {
        VStack(spacing: 0) {
            Group {
                switch store.page {
                case 0: welcome
                case 1: basics
                case 2: pluginPicks
                default: ready
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.horizontal, 44)
            .padding(.top, 36)
            footer
        }
        .frame(width: 680, height: 560)
        .task { await store.load() }
    }

    // MARK: Seiten

    private var welcome: some View {
        VStack(spacing: 18) {
            appIcon
                .frame(width: 96, height: 96)
            Text("Willkommen bei Zeitspur").font(.largeTitle.weight(.bold))
            Text("Zeitspur merkt sich, woran du am Mac gearbeitet hast – damit du und Claude später nachsehen könnt, was wann war.")
                .font(.title3)
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 14) {
                point("camera.viewfinder", "Bildschirmfotos mit erkanntem Text", "Nur wenn sich etwas ändert, sparsam im Akkubetrieb.")
                point("lock.fill", "Verschlüsselt auf diesem Mac", "Der Schlüssel liegt im Schlüsselbund, nichts verlässt den Mac.")
                point("eye.slash", "Ausnahmen und private Fenster", "Ausgeschlossene Programme und private Browserfenster werden geschwärzt.")
            }
            .padding(.top, 8)
            Spacer()
        }
    }

    /// Im App-Paket das Zeitspur-Symbol; aus dem Quelltext (Python) ein Ersatz statt des Python-Symbols.
    @ViewBuilder
    private var appIcon: some View {
        if Bundle.main.bundleIdentifier == "io.github.tim-schaller.Zeitspur" {
            Image(nsImage: NSApp.applicationIconImage).resizable()
        } else {
            Image(systemName: "clock.arrow.circlepath")
                .resizable()
                .scaledToFit()
                .padding(12)
                .foregroundStyle(.tint)
        }
    }

    private func point(_ symbol: String, _ title: String, _ text: String) -> some View {
        HStack(alignment: .top, spacing: 14) {
            Image(systemName: symbol)
                .font(.title2)
                .foregroundStyle(.tint)
                .frame(width: 32)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.headline)
                Text(text).foregroundStyle(.secondary)
            }
        }
    }

    private var basics: some View {
        VStack(alignment: .leading, spacing: 14) {
            header("slider.horizontal.3", "Grundeinstellungen", "Alles lässt sich später in den Einstellungen ändern.")
            Form {
                Section {
                    Picker("Aufbewahren", selection: binding("retention_days", 30)) {
                        Text("1 Woche").tag(7.0)
                        Text("2 Wochen").tag(14.0)
                        Text("1 Monat").tag(30.0)
                        Text("3 Monate").tag(90.0)
                        Text("1 Jahr").tag(365.0)
                    }
                    Picker("Aufnahme alle", selection: binding("capture_interval_seconds", 5)) {
                        Text("3 Sekunden").tag(3.0)
                        Text("5 Sekunden").tag(5.0)
                        Text("10 Sekunden").tag(10.0)
                        Text("30 Sekunden").tag(30.0)
                    }
                } footer: {
                    Text("Im Akkubetrieb nimmt Zeitspur halb so oft auf.").foregroundStyle(.secondary)
                }
                Section {
                    Toggle("Beim Anmelden automatisch starten", isOn: Binding(
                        get: { store.values["autostart"]?.bool ?? true },
                        set: { store.values["autostart"] = .bool($0) }))
                } footer: {
                    Text("Sonst nimmt Zeitspur nach einem Neustart des Macs nichts auf, bis du es selbst öffnest.")
                        .foregroundStyle(.secondary)
                }
            }
            .formStyle(.grouped)
            .scrollDisabled(true)
        }
    }

    private func binding(_ key: String, _ fallback: Double) -> Binding<Double> {
        Binding(get: { store.values[key]?.number ?? fallback }, set: { store.values[key] = .number($0) })
    }

    private var pluginPicks: some View {
        VStack(alignment: .leading, spacing: 14) {
            header("puzzlepiece.extension", "Plugins", "Optional: Termine, Anrufe, Commits oder Orte zusätzlich im Zeitstrahl. Zugangsdaten trägst du danach im Plugin-Fenster ein.")
            ScrollView {
                VStack(spacing: 8) {
                    ForEach(store.plugins) { plugin in
                        Toggle(isOn: Binding(get: { store.picks.contains(plugin.id) },
                                             set: { if $0 { store.picks.insert(plugin.id) } else { store.picks.remove(plugin.id) } })) {
                            HStack(spacing: 12) {
                                PluginIcon(plugin: plugin, size: 34)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(plugin.name).font(.headline)
                                    Text(plugin.summary).font(.callout).foregroundStyle(.secondary).lineLimit(2)
                                }
                            }
                        }
                        .toggleStyle(.checkbox)
                        .disabled(!plugin.available)
                        .padding(10)
                        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 12))
                    }
                }
            }
        }
    }

    private var ready: some View {
        VStack(spacing: 18) {
            Image(systemName: "checkmark.seal.fill")
                .font(.system(size: 64))
                .foregroundStyle(.green)
            Text("Fast geschafft").font(.largeTitle.weight(.bold))
            Text("Zeitspur legt jetzt den Schlüssel im Schlüsselbund und die verschlüsselte Datenbank an.")
                .font(.title3).multilineTextAlignment(.center).foregroundStyle(.secondary)
            Label("Danach fragt macOS nach der Freigabe für Bildschirmaufnahmen. Bitte erlauben – macOS startet Zeitspur dafür einmal neu.",
                  systemImage: "record.circle")
                .padding(14)
                .glassEffect(.regular, in: .rect(cornerRadius: 14))
            if let error = store.error {
                Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red)
            }
            Spacer()
        }
    }

    private func header(_ symbol: String, _ title: String, _ text: String) -> some View {
        HStack(alignment: .top, spacing: 14) {
            Image(systemName: symbol).font(.system(size: 30)).foregroundStyle(.tint).frame(width: 40)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.title.weight(.bold))
                Text(text).foregroundStyle(.secondary)
            }
        }
    }

    // MARK: Fußleiste

    private var footer: some View {
        HStack {
            HStack(spacing: 6) {
                ForEach(0..<pages, id: \.self) { index in
                    Circle().fill(index == store.page ? Color.accentColor : Color.secondary.opacity(0.35)).frame(width: 7, height: 7)
                }
            }
            Spacer()
            if store.page > 0 {
                Button("Zurück") { store.page -= 1 }
                    .disabled(store.busy)
            }
            if store.page < pages - 1 {
                Button("Weiter") { store.page += 1 }
                    .buttonStyle(.glassProminent)
                    .keyboardShortcut(.defaultAction)
            } else {
                Button(store.busy ? "Wird eingerichtet …" : "Zeitspur starten") { Task { await store.finish() } }
                    .buttonStyle(.glassProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(store.busy)
            }
        }
        .controlSize(.large)
        .padding(20)
    }
}

@MainActor
final class SetupWindowController: NSWindowController, NSWindowDelegate {
    let store: SetupStore

    init(backend: Backend, onDone: @escaping () -> Void) {
        store = SetupStore(backend: backend)
        let host = NSHostingController(rootView: SetupView(store: store))
        let window = NSWindow(contentViewController: host)
        window.styleMask = [.titled, .closable, .fullSizeContentView]
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.title = "Zeitspur einrichten"
        window.isMovableByWindowBackground = true
        window.isReleasedWhenClosed = false
        super.init(window: window)
        store.onDone = { [weak self] in
            self?.window?.orderOut(nil)
            onDone()
        }
        window.delegate = self
        window.center()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("nicht benutzt") }

    func present() {
        NSApp.setActivationPolicy(.regular)
        window?.makeKeyAndOrderFront(nil)
        window?.orderFrontRegardless()
        NSApp.activate()
    }

    /// Schließen ohne Abschluss: Zeitspur bleibt in der Menüleiste, ein Klick dort öffnet den Assistenten wieder.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        return false
    }
}
