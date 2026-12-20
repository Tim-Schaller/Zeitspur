import AppKit
import Observation
import SwiftUI

// MARK: - Daten (plugins.Plugin.describe)

struct PluginField: Decodable, Sendable, Identifiable {
    let key: String
    let label: String
    let kind: String          // text, secret, secretlist, list, folders, bool, number, select
    let help: String
    let placeholder: String
    let defaultValue: JSONValue?
    let options: [[String]]
    let optional: Bool
    var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, label, kind, help, placeholder, options, optional
        case defaultValue = "default"
    }
}

struct PluginInfo: Decodable, Sendable, Identifiable {
    let id: String
    let name: String
    let summary: String
    let description: String
    let category: String
    let icon: String
    let color: String
    let network: String
    let account: String
    let privacy: String?
    let setupSteps: [String]
    let installed: Bool
    let available: Bool
    let unavailableReason: String?
    let credentialFields: [PluginField]
    let settingFields: [PluginField]
    let settings: [String: JSONValue]
    let hasCredentials: Bool
    let requiresCredentials: Bool
    let observes: Bool
    let problem: String?

    enum CodingKeys: String, CodingKey {
        case id, name, summary, description, category, icon, color, network, account, privacy, installed, available
        case settings, observes, problem
        case setupSteps = "setup_steps", unavailableReason = "unavailable_reason"
        case credentialFields = "credential_fields", settingFields = "setting_fields"
        case hasCredentials = "has_credentials", requiresCredentials = "requires_credentials"
    }
}

// MARK: - Zustand

@MainActor @Observable
final class PluginStore {
    let backend: Backend
    var plugins: [PluginInfo] = []
    var selectedId: String?
    var message: String?
    var error: String?
    var busy = false
    var onChange: (() -> Void)?

    init(backend: Backend) {
        self.backend = backend
    }

    var selected: PluginInfo? { plugins.first { $0.id == selectedId } }

    func load() async {
        do {
            plugins = try await backend.call("list_plugins", as: [PluginInfo].self)
            if selectedId == nil { selectedId = plugins.first(where: \.installed)?.id ?? plugins.first?.id }
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// Eine Aktion ausführen, Meldung zeigen, Liste neu laden.
    func run(_ method: String, _ args: [Any], success: String? = nil) async {
        busy = true
        defer { busy = false }
        message = nil
        error = nil
        do {
            let result = try await backend.call(method, args, as: JSONValue.self)
            if case .object(let dict) = result, case .string(let text)? = dict["message"], !text.isEmpty {
                message = text
            } else {
                message = success
            }
            await load()
            onChange?()
        } catch {
            self.error = error.localizedDescription
        }
    }

    func reveal(_ id: String) async -> [String: String]? {
        do {
            let values = try await backend.call("reveal_plugin_credentials", [id], as: [String: JSONValue].self)
            return values.compactMapValues { value in
                switch value {
                case .string(let s): return s
                case .array(let a): return a.compactMap(\.string).joined(separator: "\n")
                default: return nil
                }
            }
        } catch {
            self.error = error.localizedDescription
            return nil
        }
    }
}

// MARK: - Liste

struct PluginSidebar: View {
    @Bindable var store: PluginStore

    var body: some View {
        List(selection: $store.selectedId) {
            let installed = store.plugins.filter(\.installed)
            if !installed.isEmpty {
                Section("Hinzugefügt") {
                    ForEach(installed) { row($0) }
                }
            }
            Section("Verfügbar") {
                ForEach(store.plugins.filter { !$0.installed }) { row($0) }
            }
        }
        .listStyle(.sidebar)
        .task { await store.load() }
    }

    private func row(_ plugin: PluginInfo) -> some View {
        HStack(spacing: 10) {
            PluginIcon(plugin: plugin, size: 26)
            VStack(alignment: .leading, spacing: 1) {
                Text(plugin.name).lineLimit(1)
                if plugin.installed, let problem = plugin.problem {
                    Text(problem).font(.caption).foregroundStyle(.orange).lineLimit(1)
                } else {
                    Text(plugin.category).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
        }
        .tag(plugin.id)
    }
}

struct PluginIcon: View {
    let plugin: PluginInfo
    let size: CGFloat

    var body: some View {
        RoundedRectangle(cornerRadius: size * 0.24, style: .continuous)
            .fill(Color(nsColor: NSColor(hex: plugin.color)).opacity(0.22))
            .frame(width: size, height: size)
            .overlay(Text(plugin.icon).font(.system(size: size * 0.58)))
    }
}

extension PluginInfo {
    /// Symbol fürs Plugin-Menü der Symbolleiste: dieselbe zart getönte Kachel wie PluginIcon, bei einem Problem
    /// mit orangem Warnzeichen in der Ecke.
    func menuImage(size: CGFloat = 20) -> NSImage {
        let tint = NSColor(hex: color).withAlphaComponent(0.22)
        let emoji = NSAttributedString(string: icon, attributes: [.font: NSFont.systemFont(ofSize: size * 0.6)])
        let warning = problem == nil ? nil : NSImage(systemSymbolName: "exclamationmark.circle.fill", accessibilityDescription: nil)?
            .withSymbolConfiguration(NSImage.SymbolConfiguration(paletteColors: [.white, .systemOrange]))
        let image = NSImage(size: NSSize(width: size, height: size), flipped: false) { rect in
            tint.setFill()
            NSBezierPath(roundedRect: rect, xRadius: size * 0.24, yRadius: size * 0.24).fill()
            let textSize = emoji.size()
            emoji.draw(at: NSPoint(x: rect.midX - textSize.width / 2, y: rect.midY - textSize.height / 2))
            if let warning {
                let badge = size * 0.5
                warning.draw(in: NSRect(x: rect.maxX - badge, y: rect.minY, width: badge, height: badge))
            }
            return true
        }
        image.accessibilityDescription = problem
        return image
    }
}

// MARK: - Details

struct PluginDetail: View {
    @Bindable var store: PluginStore
    @State private var credentials: [String: String] = [:]
    @State private var settings: [String: JSONValue] = [:]
    @State private var confirmRemove = false
    @State private var revealed: [String: String]?

    var body: some View {
        if let plugin = store.selected {
            Form {
                header(plugin)
                if !plugin.available, let reason = plugin.unavailableReason {
                    Section { Label(reason, systemImage: "exclamationmark.triangle").foregroundStyle(.orange) }
                }
                if !plugin.description.isEmpty {
                    Section("Was es tut") {
                        Text(plugin.description).textSelection(.enabled)
                        if let privacy = plugin.privacy, !privacy.isEmpty {
                            Label(privacy, systemImage: "hand.raised").foregroundStyle(.secondary)
                        }
                    }
                }
                if plugin.installed {
                    if !plugin.setupSteps.isEmpty && !plugin.hasCredentials && plugin.requiresCredentials {
                        Section("Einrichtung") {
                            ForEach(Array(plugin.setupSteps.enumerated()), id: \.offset) { index, step in
                                Label { Text(step).textSelection(.enabled) } icon: {
                                    Text("\(index + 1)").font(.caption.weight(.bold)).frame(width: 18, height: 18)
                                        .background(Circle().fill(.tint.opacity(0.2)))
                                }
                            }
                        }
                    }
                    if !plugin.credentialFields.isEmpty { credentialSection(plugin) }
                    if !plugin.settingFields.isEmpty { settingsSection(plugin) }
                }
                statusSection
            }
            .formStyle(.grouped)
            .id(plugin.id)                        // anderes Plugin: Eingaben zurücksetzen
            .onAppear { load(plugin) }
            .onChange(of: store.selectedId) { if let p = store.selected { load(p) } }
            .confirmationDialog("„\(plugin.name)“ entfernen?", isPresented: $confirmRemove) {
                Button("Entfernen", role: .destructive) { Task { await store.run("remove_plugin", [plugin.id], success: "Entfernt.") } }
            } message: {
                Text("Zugangsdaten und alle Ereignisse dieses Plugins werden gelöscht. Beim erneuten Hinzufügen holt Zeitspur sie aus der Quelle zurück.")
            }
            .sheet(isPresented: Binding(get: { revealed != nil }, set: { if !$0 { revealed = nil } })) {
                revealSheet(plugin)
            }
        } else {
            ContentUnavailableView("Kein Plugin gewählt", systemImage: "puzzlepiece.extension")
        }
    }

    private func load(_ plugin: PluginInfo) {
        credentials = [:]
        settings = plugin.settings
        store.message = nil
        store.error = nil
    }

    private func header(_ plugin: PluginInfo) -> some View {
        Section {
            HStack(alignment: .top, spacing: 14) {
                PluginIcon(plugin: plugin, size: 54)
                VStack(alignment: .leading, spacing: 4) {
                    Text(plugin.name).font(.title2.weight(.semibold))
                    Text(plugin.summary).foregroundStyle(.secondary)
                    HStack(spacing: 6) {
                        badge(plugin.network == "online" ? "online" : "lokal", plugin.network == "online" ? "network" : "lock.laptopcomputer")
                        if plugin.account == "token" { badge("Zugangsdaten nötig", "key") }
                        if plugin.account == "app" { badge("App-Registrierung", "building.2") }
                        if plugin.observes { badge("ab Hinzufügen", "clock") }
                    }
                    .padding(.top, 4)
                }
                Spacer()
                if plugin.installed {
                    Button("Entfernen …", role: .destructive) { confirmRemove = true }
                } else {
                    Button("Hinzufügen") { Task { await store.run("add_plugin", [plugin.id], success: "Hinzugefügt.") } }
                        .buttonStyle(.glassProminent)
                        .disabled(!plugin.available || store.busy)
                }
            }
            .padding(.vertical, 4)
        }
    }

    private func badge(_ text: String, _ symbol: String) -> some View {
        Label(text, systemImage: symbol)
            .font(.caption)
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(.quaternary, in: Capsule())
    }

    private func credentialSection(_ plugin: PluginInfo) -> some View {
        Section {
            ForEach(plugin.credentialFields) { field in
                fieldControl(field, text: Binding(get: { credentials[field.key] ?? "" }, set: { credentials[field.key] = $0 }),
                             secret: field.kind.hasPrefix("secret"))
            }
            HStack {
                Button("Sichern und testen") {
                    let values = credentials.filter { !$0.value.isEmpty }
                    Task { await store.run("save_plugin_credentials", [plugin.id, values]); credentials = [:] }
                }
                .buttonStyle(.glassProminent)
                .disabled(credentials.values.allSatisfy(\.isEmpty) || store.busy)
                Spacer()
                if plugin.hasCredentials {
                    Button("Anzeigen …") { Task { revealed = await store.reveal(plugin.id) } }
                    Button("Löschen", role: .destructive) {
                        Task { await store.run("clear_plugin_credentials", [plugin.id], success: "Zugangsdaten gelöscht.") }
                    }
                }
            }
        } header: {
            Text("Zugangsdaten")
        } footer: {
            Text(plugin.hasCredentials
                 ? "Gespeichert – verschlüsselt, der Schlüssel liegt im Schlüsselbund. Neue Werte ersetzen die alten."
                 : "Werden verschlüsselt gespeichert, der Schlüssel liegt im Schlüsselbund.")
                .font(.callout).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func settingsSection(_ plugin: PluginInfo) -> some View {
        Section("Einstellungen") {
            ForEach(plugin.settingFields) { field in
                switch field.kind {
                case "bool":
                    VStack(alignment: .leading, spacing: 4) {
                        Toggle(field.label, isOn: Binding(get: { settings[field.key]?.bool ?? false },
                                                          set: { settings[field.key] = .bool($0) }))
                        if !field.help.isEmpty { Text(field.help).font(.caption).foregroundStyle(.secondary) }
                    }
                case "select":
                    Picker(field.label, selection: Binding(get: { settings[field.key]?.string ?? "" },
                                                           set: { settings[field.key] = .string($0) })) {
                        ForEach(field.options, id: \.self) { option in Text(option.last ?? "").tag(option.first ?? "") }
                    }
                case "folders":
                    foldersControl(field)
                default:
                    fieldControl(field, text: Binding(get: { settings[field.key]?.lines ?? settings[field.key]?.number.map { String($0) } ?? "" },
                                                      set: { settings[field.key] = .string($0) }), secret: false)
                }
            }
            HStack {
                Button("Einstellungen sichern") {
                    let values = settings.mapValues(\.any)
                    Task { await store.run("save_plugin_settings", [plugin.id, values], success: "Gesichert.") }
                }
                .disabled(store.busy)
                Spacer()
                Button("Verbindung testen") { Task { await store.run("test_plugin", [plugin.id]) } }
                    .disabled(store.busy)
            }
        }
    }

    private func foldersControl(_ field: PluginField) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(field.label)
            let folders = (settings[field.key]?.lines ?? "").split(separator: "\n").map(String.init)
            ForEach(folders, id: \.self) { folder in
                HStack {
                    Image(systemName: "folder")
                    Text(folder).lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Button { settings[field.key] = .string(folders.filter { $0 != folder }.joined(separator: "\n")) } label: {
                        Image(systemName: "minus.circle")
                    }
                    .buttonStyle(.borderless)
                }
            }
            Button("Ordner hinzufügen …") {
                let panel = NSOpenPanel()
                panel.canChooseDirectories = true
                panel.canChooseFiles = false
                panel.allowsMultipleSelection = true
                if panel.runModal() == .OK {
                    let added = panel.urls.map(\.path).filter { !folders.contains($0) }
                    settings[field.key] = .string((folders + added).joined(separator: "\n"))
                }
            }
            if !field.help.isEmpty { Text(field.help).font(.caption).foregroundStyle(.secondary) }
        }
    }

    @ViewBuilder
    private func fieldControl(_ field: PluginField, text: Binding<String>, secret: Bool) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if field.kind == "list" || field.kind == "secretlist" {
                Text(field.label)
                TextEditor(text: text)
                    .font(.system(.body, design: .monospaced))
                    .frame(minHeight: 70)
                    .scrollContentBackground(.hidden)
                    .padding(6)
                    .background(.background.secondary, in: RoundedRectangle(cornerRadius: 8))
            } else if secret {
                SecureField(field.label, text: text, prompt: Text(field.placeholder.isEmpty ? "" : field.placeholder))
            } else {
                TextField(field.label, text: text, prompt: Text(field.placeholder))
            }
            if !field.help.isEmpty { Text(field.help).font(.caption).foregroundStyle(.secondary) }
        }
    }

    @ViewBuilder
    private var statusSection: some View {
        if let error = store.error {
            Section { Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red).textSelection(.enabled) }
        } else if let message = store.message {
            Section { Label(message, systemImage: "checkmark.circle.fill").foregroundStyle(.green).textSelection(.enabled) }
        }
    }

    private func revealSheet(_ plugin: PluginInfo) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Zugangsdaten von „\(plugin.name)“").font(.headline)
            Text("Nur für dich sichtbar – schließe das Fenster, wenn du fertig bist.").font(.callout).foregroundStyle(.secondary)
            ForEach((revealed ?? [:]).sorted(by: { $0.key < $1.key }), id: \.key) { key, value in
                VStack(alignment: .leading, spacing: 2) {
                    Text(plugin.credentialFields.first { $0.key == key }?.label ?? key).font(.caption).foregroundStyle(.secondary)
                    Text(value).font(.system(.body, design: .monospaced)).textSelection(.enabled)
                }
            }
            HStack {
                Spacer()
                Button("Fertig") { revealed = nil }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(width: 460)
    }
}

// MARK: - Fenster

@MainActor
final class PluginsWindowController: NSWindowController {
    private let store: PluginStore

    init(backend: Backend) {
        store = PluginStore(backend: backend)
        let split = NSSplitViewController()
        let list = NSHostingController(rootView: PluginSidebar(store: store))
        list.sizingOptions = []
        let detail = NSHostingController(rootView: PluginDetail(store: store))
        detail.sizingOptions = []
        let sidebar = NSSplitViewItem(sidebarWithViewController: list)
        sidebar.minimumThickness = 220
        sidebar.maximumThickness = 300
        let content = NSSplitViewItem(viewController: detail)
        content.minimumThickness = 480
        for item in [sidebar, content] { item.automaticallyAdjustsSafeAreaInsets = true }
        split.splitViewItems = [sidebar, content]
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 920, height: 640),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                              backing: .buffered, defer: false)
        window.contentViewController = split
        window.title = "Plugins"
        window.toolbarStyle = .unified
        window.titlebarSeparatorStyle = .none
        window.isReleasedWhenClosed = false
        let toolbar = NSToolbar(identifier: "ZeitspurPlugins")
        toolbar.displayMode = .iconOnly
        window.toolbar = toolbar
        window.setContentSize(NSSize(width: 920, height: 640))
        window.minSize = NSSize(width: 760, height: 480)
        window.center()
        super.init(window: window)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("nicht benutzt") }

    /// Nach Hinzufügen, Entfernen, Speichern: der Zeitstrahl lädt Plugins und Tag neu.
    var onChange: (() -> Void)? {
        get { store.onChange }
        set { store.onChange = newValue }
    }

    func present(selecting id: String? = nil) {
        if let id { store.selectedId = id }
        Task { await store.load() }
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }
}
