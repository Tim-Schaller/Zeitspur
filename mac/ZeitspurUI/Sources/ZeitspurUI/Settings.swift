import AppKit
import Observation
import SwiftUI
import UniformTypeIdentifiers

// MARK: - Felder

/// Ein Einstellungsfeld - dieselben Schlüssel wie config.yaml (Bridge get_config/save_config), Texte für den Mac.
struct SettingField: Identifiable {
    enum Kind {
        case integer(ClosedRange<Double>)
        case number(ClosedRange<Double>, step: Double)
        case optionalNumber(ClosedRange<Double>)
        case text(placeholder: String)
        case bool
        case lines(placeholder: String)
        case choice([(value: String, label: String)])
        case databasePath
    }

    let key: String
    let label: String
    var help: String = ""
    let kind: Kind
    var id: String { key }
}

struct SettingSection: Identifiable {
    let title: String
    var footer: String = ""
    let fields: [SettingField]
    var id: String { title }
}

struct SettingTab: Identifiable {
    let title: String
    let symbol: String
    let sections: [SettingSection]
    var actions = false          // "Allgemein": Datenordner, Protokolle, Verdichten
    var needsLocations = false
    var id: String { title }
}

enum SettingsCatalog {
    static let tabs: [SettingTab] = [
        SettingTab(title: "Allgemein", symbol: "gearshape", sections: [
            SettingSection(title: "Start", fields: [
                SettingField(key: "autostart", label: "Beim Anmelden automatisch starten",
                             help: "Zeitspur startet unauffällig in der Menüleiste; die Aufnahme beginnt kurz verzögert.",
                             kind: .bool),
            ]),
            SettingSection(title: "Termine und Anrufe", footer: "Wie oft Zeitspur Kalender, Anrufe und andere Plugins abgleicht.", fields: [
                SettingField(key: "events_sync_minutes", label: "Abgleich alle (Minuten)", kind: .integer(1...1440)),
                SettingField(key: "events_window_days", label: "Zeitraum (± Tage)", kind: .integer(1...90)),
            ]),
            SettingSection(title: "Protokoll", fields: [
                SettingField(key: "log_level", label: "Protokollstufe", kind: .choice([
                    ("INFO", "Normal"), ("WARNING", "Nur Warnungen"), ("ERROR", "Nur Fehler"),
                    ("DEBUG", "Ausführlich (nach Neustart)")])),
            ]),
        ], actions: true),
        SettingTab(title: "Aufnahme", symbol: "record.circle", sections: [
            SettingSection(title: "Bildschirm", fields: [
                SettingField(key: "capture_interval_seconds", label: "Aufnahme alle (Sekunden)",
                             help: "Wie oft der Bildschirm geprüft wird. Im Akkubetrieb doppelt so lange.",
                             kind: .integer(2...60)),
                SettingField(key: "change_threshold", label: "Änderungsschwelle",
                             help: "Anteil der Bildpunkte, die sich ändern müssen, damit ein neues Bild gespeichert wird (0,01 = 1 %).",
                             kind: .number(0...1, step: 0.001)),
                SettingField(key: "max_block_minutes", label: "Spätestens neues Bild nach (Minuten)", kind: .integer(1...240)),
            ]),
            SettingSection(title: "Pausen", fields: [
                SettingField(key: "idle_pause_minutes", label: "Pause ohne Eingaben nach (Minuten)",
                             help: "Ohne Maus und Tastatur pausiert die Aufnahme von selbst.", kind: .integer(1...240)),
                SettingField(key: "pause_while_gaming", label: "Beim Spielen pausieren",
                             help: "Solange ein Spiel die vorderste App ist, nimmt Zeitspur nichts auf.", kind: .bool),
                SettingField(key: "record_only_in_focus", label: "Nur in einem Fokus aufnehmen",
                             help: "Zeitspur nimmt nur auf, solange ein Fokus an ist, dessen Zeitspur-Filter die Aufnahme erlaubt. Einrichten unter Systemeinstellungen › Fokus › Fokusfilter.",
                             kind: .bool),
                SettingField(key: "min_free_disk_gb", label: "Pause unter freiem Speicher (GB)", kind: .number(0...1000, step: 0.5)),
            ]),
        ]),
        SettingTab(title: "Speicher", symbol: "internaldrive", sections: [
            SettingSection(title: "Aufbewahrung", fields: [
                SettingField(key: "retention_days", label: "Aufbewahren (Tage)",
                             help: "Ältere Einträge werden täglich gelöscht und der Platz freigegeben.", kind: .integer(1...3650)),
                SettingField(key: "max_db_size_gb", label: "Höchstens (GB)",
                             help: "Wird es mehr, fallen die ältesten Tage zuerst weg.", kind: .number(0.1...10_000, step: 0.1)),
            ]),
            SettingSection(title: "Bilder", fields: [
                SettingField(key: "max_image_width", label: "Größte Bildbreite (Pixel)",
                             help: "Größere Bildschirmfotos werden vor dem Speichern verkleinert.", kind: .integer(640...7680)),
                SettingField(key: "webp_quality", label: "Bildqualität (30–95)", kind: .integer(30...95)),
            ]),
            SettingSection(title: "Datenbank", footer: "Verschlüsselt (AES-256), der Schlüssel liegt im Schlüsselbund. Ein neuer Ort gilt nach einem Neustart von Zeitspur.", fields: [
                SettingField(key: "db_path", label: "Speicherort", kind: .databasePath),
            ]),
        ]),
        SettingTab(title: "Texterkennung", symbol: "text.viewfinder", sections: [
            SettingSection(title: "Erkennung", footer: "Am Mac erkennt Apple Vision den Text – auf dem Gerät, nichts verlässt den Mac.", fields: [
                SettingField(key: "ocr_language", label: "Sprachen",
                             help: "Kürzel mit + verbunden, z. B. deu+eng (nach Neustart).", kind: .text(placeholder: "deu+eng")),
                SettingField(key: "ocr_min_confidence", label: "Mindestsicherheit (%)",
                             help: "Unsichere Wörter werden verworfen.", kind: .integer(0...100)),
            ]),
        ]),
        SettingTab(title: "Datenschutz", symbol: "hand.raised", sections: [
            SettingSection(title: "Ausgeschlossene Programme", footer: "Ein Muster je Zeile (regulärer Ausdruck, Groß-/Kleinschreibung egal). Solche Fenster werden geschwärzt, die Aufnahme läuft weiter.", fields: [
                SettingField(key: "excluded_process_regex", label: "Programme", kind: .lines(placeholder: "z. B. 1Password")),
            ]),
            SettingSection(title: "Ausgeschlossene Fenstertitel", footer: "z. B. .*Inkognito.* oder .*Banking.* – private Browserfenster erkennt Zeitspur selbst.", fields: [
                SettingField(key: "excluded_title_regex", label: "Fenstertitel", kind: .lines(placeholder: ".*Banking.*")),
            ]),
        ]),
        SettingTab(title: "Orte", symbol: "mappin.and.ellipse", sections: [
            SettingSection(title: "Karte", footer: "Für die Karte lädt macOS Kartenmaterial von Apple – Apple erfährt dabei, welche Gegend du ansiehst. Standardmäßig aus.", fields: [
                SettingField(key: "map_enabled", label: "Orte auf der Karte zeigen", kind: .bool),
            ]),
            SettingSection(title: "Bekannte Orte", footer: "Macht aus Koordinaten Namen. Je Zeile: Name;Breite;Länge (optional ;Radius in Metern). Am einfachsten benennst du einen Ort direkt im Zeitstrahl.", fields: [
                SettingField(key: "known_places", label: "Orte", kind: .lines(placeholder: "Büro;52.5163;13.3777;200")),
            ]),
            SettingSection(title: "Bezugspunkt", footer: "Ein benannter Bezugspunkt zählt automatisch als bekannter Ort.", fields: [
                SettingField(key: "map_home_label", label: "Name", kind: .text(placeholder: "z. B. Büro")),
                SettingField(key: "map_home_lat", label: "Breite", kind: .optionalNumber(-90...90)),
                SettingField(key: "map_home_lon", label: "Länge", kind: .optionalNumber(-180...180)),
            ]),
        ], needsLocations: true),
    ]
}

// MARK: - Zustand

@MainActor @Observable
final class SettingsStore {
    let backend: Backend
    var values: [String: JSONValue] = [:]
    var loaded = false
    var status: String?
    var error: String?
    var restartNote = false
    var locations = true
    var version = ""
    private var pending: [String: Task<Void, Never>] = [:]

    init(backend: Backend) {
        self.backend = backend
    }

    func load() async {
        do {
            values = try await backend.call("get_config", as: [String: JSONValue].self)
            if let state = try? await backend.call("get_state", as: [String: JSONValue].self) {
                if case .object(let features)? = state["features"], case .bool(let on)? = features["locations"] { locations = on }
                if case .string(let v)? = state["version"] { version = v }
            }
            loaded = true
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// Wert ändern und nach kurzer Pause speichern (Tippen soll nicht bei jedem Zeichen speichern).
    func set(_ key: String, _ value: JSONValue, delay: Duration = .milliseconds(700)) {
        values[key] = value
        pending[key]?.cancel()
        pending[key] = Task {
            try? await Task.sleep(for: delay)
            guard !Task.isCancelled else { return }
            await save(key, value)
        }
    }

    private func save(_ key: String, _ value: JSONValue) async {
        do {
            let result = try await backend.call("save_config", [[key: value.any]], as: [String: JSONValue].self)
            if case .bool(true)? = result["restart_required"] { restartNote = true }
            error = nil
            status = "Gesichert"
            try? await Task.sleep(for: .seconds(2))
            if status == "Gesichert" { status = nil }
        } catch {
            self.error = error.localizedDescription
        }
    }

    func action(_ method: String) async {
        do {
            let result = try await backend.call(method, as: JSONValue.self)
            if case .object(let dict) = result, case .string(let message)? = dict["message"] { status = message }
        } catch {
            self.error = error.localizedDescription
        }
    }
}

extension JSONValue {
    /// Für die Bridge (JSONSerialization).
    var any: Any {
        switch self {
        case .null: return NSNull()
        case .bool(let b): return b
        case .number(let n): return n
        case .string(let s): return s
        case .array(let a): return a.map(\.any)
        case .object(let o): return o.mapValues(\.any)
        }
    }

    var number: Double? { if case .number(let n) = self { return n }; return nil }
    var string: String? { if case .string(let s) = self { return s }; return nil }
    var bool: Bool? { if case .bool(let b) = self { return b }; return nil }
    var lines: String {
        if case .array(let items) = self { return items.compactMap(\.string).joined(separator: "\n") }
        return string ?? ""
    }
}

// MARK: - Ansicht

struct SettingsTabView: View {
    let tab: SettingTab
    @Bindable var store: SettingsStore

    var body: some View {
        Form {
            if !store.loaded {
                ProgressView().frame(maxWidth: .infinity)
            } else if tab.needsLocations && !store.locations {
                Text("Orte gibt es in dieser Ausgabe nicht.").foregroundStyle(.secondary)
            } else {
                ForEach(tab.sections) { section in
                    Section {
                        ForEach(section.fields) { field in
                            FieldRow(field: field, store: store)
                        }
                    } header: {
                        Text(section.title)
                    } footer: {
                        if !section.footer.isEmpty {
                            Text(section.footer)
                                .font(.callout)
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
                if tab.actions { actions }
            }
            statusLine
        }
        .formStyle(.grouped)
        .frame(width: 640)
        .fixedSize(horizontal: false, vertical: true)
        .task { if !store.loaded { await store.load() } }
    }

    private var actions: some View {
        Section("Daten") {
            HStack {
                Button("Datenordner öffnen") { Task { await store.action("open_data_dir") } }
                Button("Protokolle öffnen") { Task { await store.action("open_logs") } }
                Spacer()
                Button("Datenbank verdichten …") { Task { await store.action("compact_database") } }
                    .help("Gibt Platz frei, den gelöschte Einträge hinterlassen haben. Kann bei großen Datenbanken eine Weile dauern.")
            }
            if !store.version.isEmpty {
                LabeledContent("Version", value: store.version)
            }
        }
    }

    @ViewBuilder
    private var statusLine: some View {
        if let error = store.error {
            Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red)
        } else if store.restartNote {
            Label("Einige Änderungen wirken erst nach einem Neustart von Zeitspur.", systemImage: "arrow.clockwise")
                .foregroundStyle(.orange)
        } else if let status = store.status {
            Label(status, systemImage: "checkmark.circle.fill").foregroundStyle(.green)
        }
    }
}

struct FieldRow: View {
    let field: SettingField
    @Bindable var store: SettingsStore

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            control
            if !field.help.isEmpty {
                Text(field.help).font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder
    private var control: some View {
        switch field.kind {
        case .bool:
            Toggle(field.label, isOn: Binding(get: { store.values[field.key]?.bool ?? false },
                                              set: { store.set(field.key, .bool($0), delay: .zero) }))
        case .integer(let range):
            LabeledContent(field.label) {
                HStack(spacing: 6) {
                    TextField("", value: Binding(get: { Int(store.values[field.key]?.number ?? range.lowerBound) },
                                                 set: { store.set(field.key, .number(Double(min(max(Double($0), range.lowerBound), range.upperBound)))) }),
                              format: .number)
                        .multilineTextAlignment(.trailing)
                        .frame(width: 80)
                    Stepper("", value: Binding(get: { store.values[field.key]?.number ?? range.lowerBound },
                                               set: { store.set(field.key, .number($0)) }),
                            in: range, step: 1)
                        .labelsHidden()
                }
            }
        case .number(let range, let step):
            LabeledContent(field.label) {
                HStack(spacing: 6) {
                    TextField("", value: Binding(get: { store.values[field.key]?.number ?? range.lowerBound },
                                                 set: { store.set(field.key, .number(min(max($0, range.lowerBound), range.upperBound))) }),
                              format: .number.precision(.fractionLength(0...3)))
                        .multilineTextAlignment(.trailing)
                        .frame(width: 80)
                    Stepper("", value: Binding(get: { store.values[field.key]?.number ?? range.lowerBound },
                                               set: { store.set(field.key, .number(($0 * 1000).rounded() / 1000)) }),
                            in: range, step: step)
                        .labelsHidden()
                }
            }
        case .optionalNumber:
            LabeledContent(field.label) {
                TextField("leer", text: Binding(
                    get: { store.values[field.key]?.number.map { String($0) } ?? "" },
                    set: { text in
                        let trimmed = text.replacingOccurrences(of: ",", with: ".").trimmingCharacters(in: .whitespaces)
                        store.set(field.key, trimmed.isEmpty ? .null : (Double(trimmed).map { .number($0) } ?? .string(trimmed)))
                    }))
                    .multilineTextAlignment(.trailing)
                    .frame(width: 140)
            }
        case .text(let placeholder):
            TextField(field.label, text: Binding(get: { store.values[field.key]?.string ?? "" },
                                                 set: { store.set(field.key, .string($0)) }),
                      prompt: Text(placeholder))
        case .lines(let placeholder):
            VStack(alignment: .leading, spacing: 6) {
                TextEditor(text: Binding(get: { store.values[field.key]?.lines ?? "" },
                                         set: { store.set(field.key, .string($0), delay: .seconds(1)) }))
                    .font(.system(.body, design: .monospaced))
                    .frame(minHeight: 90)
                    .scrollContentBackground(.hidden)
                    .padding(6)
                    .background(.background.secondary, in: RoundedRectangle(cornerRadius: 8))
                    .overlay(alignment: .topLeading) {
                        if (store.values[field.key]?.lines ?? "").isEmpty {
                            Text(placeholder).foregroundStyle(.tertiary).padding(11).allowsHitTesting(false)
                        }
                    }
            }
        case .choice(let options):
            Picker(field.label, selection: Binding(get: { store.values[field.key]?.string ?? options.first?.value ?? "" },
                                                   set: { store.set(field.key, .string($0), delay: .zero) })) {
                ForEach(options, id: \.value) { option in Text(option.label).tag(option.value) }
            }
        case .databasePath:
            LabeledContent(field.label) {
                HStack {
                    Text(store.values[field.key]?.string ?? "")
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                    Button("Ändern …") { chooseDatabase() }
                }
            }
        }
    }

    private func chooseDatabase() {
        let panel = NSSavePanel()
        panel.title = "Speicherort der Datenbank"
        panel.nameFieldStringValue = "zeitspur.db"
        panel.canCreateDirectories = true
        if let current = store.values[field.key]?.string {
            panel.directoryURL = URL(fileURLWithPath: (current as NSString).expandingTildeInPath).deletingLastPathComponent()
        }
        if panel.runModal() == .OK, let url = panel.url {
            store.set(field.key, .string(url.path), delay: .zero)
        }
    }
}

// MARK: - Fenster

/// Tabs, die dem Fenster ihren Namen geben (wie in den Einstellungen von Safari oder Mail).
final class TitledTabViewController: NSTabViewController {
    override func tabView(_ tabView: NSTabView, didSelect tabViewItem: NSTabViewItem?) {
        super.tabView(tabView, didSelect: tabViewItem)
        view.window?.title = tabViewItem?.label ?? "Einstellungen"
    }
}

/// Einstellungsfenster wie bei Safari oder Mail: Tabs mit Symbolen in der Symbolleiste, das Fenster passt
/// seine Höhe dem Tab an.
@MainActor
final class SettingsWindowController: NSWindowController, NSWindowDelegate {
    private let store: SettingsStore

    init(backend: Backend) {
        store = SettingsStore(backend: backend)
        let tabs = TitledTabViewController()
        tabs.tabStyle = .toolbar
        tabs.transitionOptions = [.crossfade, .allowUserInteraction]
        for tab in SettingsCatalog.tabs {
            let host = NSHostingController(rootView: SettingsTabView(tab: tab, store: store))
            host.sizingOptions = [.preferredContentSize]
            let item = NSTabViewItem(viewController: host)
            item.label = tab.title
            item.image = NSImage(systemSymbolName: tab.symbol, accessibilityDescription: tab.title)
            tabs.addTabViewItem(item)
        }
        let window = NSWindow(contentViewController: tabs)
        window.styleMask = [.titled, .closable]
        window.toolbarStyle = .preference
        window.title = SettingsCatalog.tabs.first?.title ?? "Einstellungen"
        window.isReleasedWhenClosed = false
        super.init(window: window)
        window.delegate = self
        window.center()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("nicht benutzt") }

    func present() {
        Task { await store.load() }
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }
}
