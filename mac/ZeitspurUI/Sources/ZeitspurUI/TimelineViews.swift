import AppKit
import SwiftUI

/// Mittlere Spalte: Zeitstrahl - oder die Treffer, solange im Suchfeld etwas steht.
struct MainPane: View {
    @Bindable var store: TimelineStore

    var body: some View {
        if store.query.trimmingCharacters(in: .whitespaces).isEmpty {
            TimelineContentView(store: store)
        } else {
            SearchResultsView(store: store)
        }
    }
}

// MARK: - Seitenleiste

struct SidebarView: View {
    @Bindable var store: TimelineStore

    var body: some View {
        List(selection: Binding(get: { store.dayKey }, set: { if let key = $0 { store.go(toDay: key) } })) {
            Section("Aufnahme") {
                RecordingStatusRow(store: store)
                    .selectionDisabled()
            }
            Section("Plugins") {
                ForEach(store.plugins) { plugin in
                    HStack(spacing: 8) {
                        PluginIcon(plugin: plugin, size: 20)
                        Text(plugin.name).lineLimit(1)
                        Spacer()
                        if plugin.problem != nil {
                            Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.orange)
                                .help(plugin.problem ?? "")
                        }
                    }
                    .contentShape(Rectangle())
                    .onTapGesture { ZSUIController.shared.showPlugins(selecting: plugin.id) }
                    .selectionDisabled()
                }
                Button { ZSUIController.shared.showPlugins(selecting: nil) } label: {
                    Label("Plugins hinzufügen …", systemImage: "plus.circle")
                }
                .buttonStyle(.plain)
                .foregroundStyle(.secondary)
                .selectionDisabled()
            }
            Section("Tage") {
                ForEach(dayKeys, id: \.self) { key in
                    Label(TimelineStore.title(for: key), systemImage: key == TimelineStore.isoDay(Date()) ? "clock.fill" : "calendar")
                        .tag(key)
                }
            }
        }
        .listStyle(.sidebar)
    }

    private var dayKeys: [String] {
        var keys = store.days
        let today = TimelineStore.isoDay(Date())
        if !keys.contains(today) { keys.insert(today, at: 0) }
        if !keys.contains(store.dayKey) { keys.append(store.dayKey); keys.sort(by: >) }
        return keys
    }
}

struct RecordingStatusRow: View {
    @Bindable var store: TimelineStore

    var body: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(color)
                .frame(width: 8, height: 8)
            VStack(alignment: .leading, spacing: 1) {
                Text(store.state?.captureLabel ?? "Zeitspur startet …")
                    .lineLimit(1)
                if let pending = store.state?.stats?.pendingOcr, pending > 0 {
                    Text(pending == 1 ? "1 Bild noch ohne Text" : "\(pending) Bilder noch ohne Text")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .help("Die Texterkennung holt sie nach – im Akkubetrieb erst am Netzteil.")
                }
            }
        }
        .help(store.state?.captureDetail ?? "")
    }

    private var color: Color {
        guard let state = store.state else { return .secondary }
        if state.paused { return .orange }
        if state.captureState == "error" || state.captureState == "no_disk" { return .red }
        return state.isRecording ? .green : .secondary
    }
}

// MARK: - Zeitstrahl

struct TimelineContentView: View {
    @Bindable var store: TimelineStore
    var body: some View {
        ZStack(alignment: .bottom) {
            WindowMaterial()
                .ignoresSafeArea()
            if let day = store.day, store.hasContent, let range = store.visibleRange {
                ScrollView(.vertical) {
                    VStack(alignment: .leading, spacing: 16) {
                        StatTiles(day: day, appCount: store.usageByApp.count, activeMs: store.activeMs)
                        GlassCard(title: "Zeitstrahl", systemImage: "calendar.day.timeline.left") {
                            let rows = store.rows
                            TimelineCanvas(
                                content: .init(rows: rows, dayStart: day.startMs, dayEnd: day.endMs, range: range,
                                               selectedBlockId: store.selectedBlock?.id
                                                   ?? (store.selectedEvent == nil && store.selectedPlace == nil ? store.entry?.id : nil),
                                               selectedEventId: store.selectedEvent?.id, selectedPlace: store.selectedPlace,
                                               nowMs: store.nowMs, highlightApp: store.highlightApp),
                                onPick: { store.pick($0) },
                                onRangeChange: { store.visibleRange = $0 },
                                onShowWholeDay: { store.visibleRange = store.defaultRange(for: day) },
                                onStep: { store.selectNeighbor($0) })
                            .frame(height: TimelineCanvasView.height(for: rows))
                        } accessory: {
                            zoomControls
                        }
                        if !day.locationStrip.isEmpty {
                            PlacesCard(store: store, segments: day.locationStrip)
                        }
                        if !store.usageByApp.isEmpty {
                            HStack(alignment: .top, spacing: 16) {
                                GlassCard(title: "Tagesverlauf", systemImage: "chart.bar.fill") {
                                    HourlyChart(slices: store.hourly, highlight: store.highlightApp)
                                }
                                GlassCard(title: "Meistbenutzt", systemImage: "star.fill") {
                                    TopApps(usage: store.usageByApp, highlight: $store.highlightApp)
                                }
                            }
                        }
                    }
                    .padding(.horizontal, 18)
                    .padding(.top, 14)
                    .padding(.bottom, 60)       // Platz für Hinweise unten (Pause, Freigabe)
                }
                .scrollBounceBehavior(.basedOnSize)
            } else if store.day != nil {
                ContentUnavailableView("Keine Aufnahmen", systemImage: "clock.badge.questionmark",
                                       description: Text(store.isToday ? "Für heute gibt es noch nichts. Die Aufnahme beginnt, sobald du am Mac arbeitest."
                                                                         : "An diesem Tag hat Zeitspur nichts aufgenommen."))
            } else {
                ProgressView()
                    .controlSize(.large)
            }
            overlayBar
                .padding(16)
        }
    }

    /// Schwebende Leiste unten: Hinweise und Zoom - echtes Liquid Glass über dem Inhalt.
    @ViewBuilder
    private var overlayBar: some View {
        HStack(spacing: 12) {
            if let message = store.errorMessage {
                Label(message, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
                    .padding(.horizontal, 14).padding(.vertical, 8)
                    .glassEffect(.regular, in: .capsule)
            } else if store.state?.screenCaptureAllowed == false {
                HStack(spacing: 10) {
                    Label("Zeitspur braucht noch die Freigabe für Bildschirmaufnahmen.", systemImage: "record.circle")
                    Button("Freigabe erteilen") { Task { try? await store.backend.send("request_screen_capture") } }
                        .buttonStyle(.glassProminent)
                }
                .padding(.horizontal, 14).padding(.vertical, 8)
                .glassEffect(.regular, in: .capsule)
            } else if store.state?.paused == true {
                Label("Die Aufnahme ist pausiert.", systemImage: "pause.circle")
                    .padding(.horizontal, 14).padding(.vertical, 8)
                    .glassEffect(.regular, in: .capsule)
            }
            Spacer()
        }
    }

    /// Zoom in der Kopfzeile der Zeitstrahl-Karte.
    private var zoomControls: some View {
        ControlGroup {
            Button { zoom(0.5) } label: { Label("Hineinzoomen", systemImage: "plus.magnifyingglass") }
                .help("Hineinzoomen (⌘ +)")
                .keyboardShortcut("+", modifiers: [.command])
            Button { zoom(2) } label: { Label("Herauszoomen", systemImage: "minus.magnifyingglass") }
                .help("Herauszoomen (⌘ −)")
                .keyboardShortcut("-", modifiers: [.command])
            Button {
                if let day = store.day { store.visibleRange = store.defaultRange(for: day) }
            } label: { Label("Ganzer Tag", systemImage: "arrow.left.and.right") }
                .help("Ganzen Tag zeigen (⌘ 0)")
                .keyboardShortcut("0", modifiers: [.command])
        }
        .labelStyle(.iconOnly)
        .fixedSize()
    }

    private func zoom(_ factor: Double) {
        guard let r = store.visibleRange else { return }
        let mid = (r.lowerBound + r.upperBound) / 2
        let half = Int64(Double(r.upperBound - r.lowerBound) * factor / 2)
        let clamped = min(max(half, 60_000), 13 * 3_600_000)
        store.visibleRange = (mid - clamped)...(mid + clamped)
    }
}

// MARK: - Suche

struct SearchResultsView: View {
    @Bindable var store: TimelineStore

    var body: some View {
        Group {
            if store.hits.isEmpty && !store.searching {
                ContentUnavailableView.search(text: store.query)
            } else {
                List(store.hits) { hit in
                    Button { store.open(hit: hit); store.query = "" } label: {
                        VStack(alignment: .leading, spacing: 3) {
                            HStack {
                                Text(hit.windowTitle.isEmpty ? hit.processName : hit.windowTitle)
                                    .font(.headline)
                                    .lineLimit(1)
                                Spacer()
                                Text("\(TimelineStore.title(for: hit.date)), \(hit.timeLabel)")
                                    .font(.callout)
                                    .foregroundStyle(.secondary)
                                    .monospacedDigit()
                            }
                            Text(hit.processName)
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                            if !hit.snippet.isEmpty {
                                Text(highlighted(hit.snippet))
                                    .font(.callout)
                                    .lineLimit(3)
                            }
                        }
                        .padding(.vertical, 4)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
                .overlay { if store.searching && store.hits.isEmpty { ProgressView() } }
            }
        }
    }

    /// Fundstellen sind in der Bridge mit Steuerzeichen 0x02 … 0x03 markiert.
    private func highlighted(_ snippet: String) -> AttributedString {
        var result = AttributedString()
        var bold = false
        var current = ""
        func flush() {
            var part = AttributedString(current)
            if bold {
                part.font = .callout.bold()
                part.backgroundColor = .yellow.opacity(0.35)
            }
            result += part
            current = ""
        }
        for ch in snippet {
            if ch == "\u{02}" { flush(); bold = true }
            else if ch == "\u{03}" { flush(); bold = false }
            else { current.append(ch) }
        }
        flush()
        return result
    }
}

// MARK: - Details

struct EntryInspector: View {
    @Bindable var store: TimelineStore
    @State private var confirmDelete = false

    var body: some View {
        if let event = store.selectedEvent {
            EventDetail(event: event, topInset: store.titlebarHeight)
        } else if let segment = store.selectedSegment {
            PlaceDetail(store: store, segment: segment)
        } else if let entry = store.entry {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    screenshot(entry)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(entry.windowTitle.isEmpty ? entry.processName : entry.windowTitle)
                            .font(.title3.weight(.semibold))
                            .textSelection(.enabled)
                        Text(entry.processName)
                            .foregroundStyle(.secondary)
                    }
                    Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                        row("Zeit", "\(entry.startLabel) – \(entry.endLabel)")
                        row("Dauer", entry.tsEnd > entry.tsStart ? entry.durationLabel : "Einzelbild")
                        row("Bildschirm", "Monitor \(entry.monitorId) · \(entry.width) × \(entry.height)")
                        row("Text", entry.ocrStatusLabel)
                    }
                    .font(.callout)
                    if let text = entry.ocrText, !text.isEmpty {
                        Text(text)
                            .font(.callout)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(12)
                            .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 10))
                    }
                    HStack {
                        ControlGroup {
                            Button { if let id = entry.prevId { store.showEntry(id: id) } } label: {
                                Label("Vorheriges Bild", systemImage: "chevron.left")
                            }
                            .help("Vorheriges Bild")
                            .disabled(entry.prevId == nil)
                            Button { if let id = entry.nextId { store.showEntry(id: id) } } label: {
                                Label("Nächstes Bild", systemImage: "chevron.right")
                            }
                            .help("Nächstes Bild")
                            .disabled(entry.nextId == nil)
                        }
                        .labelStyle(.iconOnly)
                        .fixedSize()
                        Spacer()
                        Button(role: .destructive) { confirmDelete = true } label: {
                            Label("Löschen", systemImage: "trash")
                        }
                    }
                    .buttonStyle(.glass)
                    .confirmationDialog("Diesen Eintrag löschen?", isPresented: $confirmDelete) {
                        Button("Eintrag löschen", role: .destructive) { Task { await store.deleteEntry(entry.id) } }
                    } message: {
                        Text("Bildschirmfoto und erkannter Text werden endgültig entfernt.")
                    }
                }
                .padding(16)
                .padding(.top, store.titlebarHeight)
            }
            .ignoresSafeArea(.container, edges: .top)   // sonst hielte SwiftUI den Platz doppelt frei
        } else {
            ContentUnavailableView("Kein Eintrag gewählt", systemImage: "rectangle.dashed",
                                   description: Text("Klicke im Zeitstrahl auf einen Block."))
        }
    }

    @ViewBuilder
    private func screenshot(_ entry: Entry) -> some View {
        let ratio = CGFloat(max(entry.width, 1)) / CGFloat(max(entry.height, 1))
        ZStack {
            RoundedRectangle(cornerRadius: 12).fill(.quaternary.opacity(0.4))
            if let image = store.image {
                Image(nsImage: image)
                    .resizable()
                    .interpolation(.high)
                    .aspectRatio(contentMode: .fit)
            } else {
                ProgressView()
            }
        }
        .aspectRatio(ratio, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.separator))
    }

    private func row(_ label: String, _ value: String) -> some View {
        GridRow {
            Text(label).foregroundStyle(.secondary)
            Text(value).monospacedDigit().textSelection(.enabled)
        }
    }
}
