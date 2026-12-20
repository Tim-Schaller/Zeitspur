import AppKit
import Observation
import SwiftUI

/// Zustand des Zeitstrahl-Fensters. Lädt nur, wenn das Fenster zu sehen ist (Energie zuerst): beim Öffnen,
/// beim Aktivieren, wenn Zeitspur eine Änderung meldet - und solange das Fenster vorn ist, einmal pro Minute.
@MainActor @Observable
final class TimelineStore {
    let backend: Backend

    var state: AppState?
    var day: Day?
    var dayKey: String = TimelineStore.isoDay(Date())
    var days: [String] = []
    /// Hinzugefügte Plugins für das Plugin-Menü der Symbolleiste (Name, Symbol, Problem).
    var plugins: [PluginInfo] = []
    var selectedBlock: Block?
    var selectedEvent: DayEvent?
    var selectedPlace: Int?
    /// In "Meistbenutzt" angeklickte App: im Zeitstrahl hervorgehoben, alles andere gedämpft.
    var highlightApp: String?
    var entry: Entry?
    var image: NSImage?
    /// Zählt Wünsche, den Inspector aufzuklappen (Klick auf einen Block, Suchtreffer).
    var inspectorRequests = 0
    var query = ""
    var hits: [SearchHit] = []
    var searching = false
    var errorMessage: String?
    /// Sichtbarer Ausschnitt in ms seit 1970 - nil = ganzer belegter Tag.
    var visibleRange: ClosedRange<Int64>?
    /// Höhe von Titel- und Symbolleiste - die Detailspalte hält genau diesen Platz frei.
    var titlebarHeight: CGFloat = 52
    /// Jetzt-Linie: wird nur beim Auffrischen gesetzt (kein eigener Takt).
    var nowMs: Int64?

    private var searchTask: Task<Void, Never>?
    private var entryTask: Task<Void, Never>?

    init(backend: Backend) {
        self.backend = backend
    }

    // MARK: Laden

    func refreshAll() async {
        await refreshState()
        await loadDays()
        await loadPlugins()
        await loadDay(keepView: true)
    }

    func loadPlugins() async {
        if let list = try? await backend.call("list_plugins", as: [PluginInfo].self) {
            plugins = list.filter(\.installed)
        }
    }

    /// Kleines Auffrischen (Zustand, heutiger Tag, Jetzt-Linie) - für den Minutentakt bei sichtbarem Fenster.
    func refreshLight() async {
        nowMs = Int64(Date().timeIntervalSince1970 * 1000)
        await refreshState()
        if isToday { await loadDay(keepView: true) }
    }

    func refreshState() async {
        do {
            state = try await backend.call("get_state", as: AppState.self)
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func loadDays() async {
        if let list = try? await backend.call("list_days", as: [String].self) {
            days = list.sorted(by: >)
        }
    }

    func loadDay(keepView: Bool = false) async {
        do {
            let loaded = try await backend.call("get_day", [dayKey], as: Day.self)
            if loaded.date != dayKey { return }       // inzwischen anderer Tag gewählt
            let previous = day
            day = loaded
            if !keepView || previous?.date != loaded.date {
                visibleRange = defaultRange(for: loaded)
            }
            if let place = selectedPlace, !loaded.locationStrip.indices.contains(place) { selectedPlace = nil }
            if let event = selectedEvent { selectedEvent = loaded.events.first { $0.id == event.id } }
            if let selected = selectedBlock {
                selectedBlock = loaded.lanes.flatMap(\.blocks).first { $0.ids.contains(selected.id) } ?? selected
            } else if entry == nil, selectedEvent == nil, selectedPlace == nil, let latest = allBlocks.last {
                select(block: latest)       // wie Mail: gleich das Neueste zeigen
            }
            errorMessage = nil
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    /// Belegter Teil des Tages mit etwas Rand, mindestens eine halbe Stunde - leerer Tag: 8 bis 18 Uhr.
    func defaultRange(for day: Day) -> ClosedRange<Int64> {
        let hour: Int64 = 3_600_000
        let starts = [day.firstMs].compactMap { $0 } + day.events.map(\.tsStart)
        let ends = [day.lastMs].compactMap { $0 } + day.events.map(\.tsEnd)
        guard let first = starts.min(), let last = ends.max() else {
            return (day.startMs + 8 * hour)...(day.startMs + 18 * hour)
        }
        let pad = max(5 * 60_000, (last - first) / 20)
        var start = first - pad, end = last + pad
        let minSpan: Int64 = 30 * 60_000
        if end - start < minSpan {
            let mid = (start + end) / 2
            start = mid - minSpan / 2
            end = mid + minSpan / 2
        }
        return max(day.startMs - hour, start)...min(day.endMs + hour, end)
    }

    func requestInspector() {
        inspectorRequests += 1
    }

    /// Untertitel des Fensters: Einträge, aktive Zeit, Zeitraum.
    var subtitle: String {
        guard let day, day.totalEntries > 0 else { return day == nil ? "" : "Keine Aufnahmen" }
        var parts = [TimelineStore.count(day.totalEntries, "Eintrag", "Einträge"),
                     "aktiv \(TimelineStore.durationText(ms: activeMs))"]
        if let first = day.firstMs, let last = day.lastMs {
            parts.append("\(TimelineStore.clock(first)) – \(TimelineStore.clock(last))")
        }
        return parts.joined(separator: " · ")
    }

    /// "1 Eintrag", "3 Einträge"
    static func count(_ n: Int, _ one: String, _ many: String) -> String {
        "\(n) \(n == 1 ? one : many)"
    }

    // MARK: Tage

    func go(toDay key: String) {
        guard key != dayKey else { return }
        dayKey = key
        highlightApp = nil
        selectedBlock = nil
        selectedEvent = nil
        selectedPlace = nil
        entry = nil
        image = nil
        Task { await loadDay() }
    }

    func shiftDay(by offset: Int) {
        guard let date = TimelineStore.date(from: dayKey),
              let target = Calendar.current.date(byAdding: .day, value: offset, to: date) else { return }
        go(toDay: TimelineStore.isoDay(target))
    }

    func goToday() {
        go(toDay: TimelineStore.isoDay(Date()))
    }

    var isToday: Bool { dayKey == TimelineStore.isoDay(Date()) }

    // MARK: Auswahl

    func select(block: Block?) {
        selectedBlock = block
        guard let block else {
            entry = nil
            image = nil
            return
        }
        showEntry(id: block.ids.last ?? block.id)
    }

    /// Zeilen des Zeitstrahls: Ereignis-Zeilen und Orte in der Reihenfolge der Plugins (plugins.LANES), weitere
    /// alphabetisch dahinter - darunter je Monitor eine Spur.
    var rows: [TimelineRow] {
        guard let day else { return [] }
        let order = state?.laneOrder ?? ["Termine", "Orte"]
        func rank(_ name: String) -> Int { (order.firstIndex(of: name) ?? 98) + 1 }
        var names = Set(day.events.map(\.laneName))
        if !day.locationStrip.isEmpty { names.insert("Orte") }
        var result: [TimelineRow] = names.sorted { (rank($0), $0) < (rank($1), $1) }.compactMap { name in
            if name == "Orte", !day.locationStrip.isEmpty { return .places(day.locationStrip) }
            let events = day.events.filter { $0.laneName == name }
            return events.isEmpty ? nil : .events(name: name, events: events)
        }
        result += day.lanes.map { .monitor($0) }
        return result
    }

    var hasContent: Bool {
        guard let day else { return false }
        return day.totalEntries > 0 || !day.events.isEmpty || !day.locationStrip.isEmpty
    }

    /// Klick in den Zeitstrahl: Block, Termin oder Ort - der Inspector zeigt jeweils das Passende.
    func pick(_ picked: TimelinePick?) {
        switch picked {
        case .block(let block)?:
            selectedEvent = nil
            selectedPlace = nil
            select(block: block)
        case .event(let event)?:
            selectedBlock = nil
            selectedPlace = nil
            selectedEvent = event
        case .place(let index)?:
            selectedBlock = nil
            selectedEvent = nil
            selectedPlace = index
        case nil:
            selectedEvent = nil
            selectedPlace = nil
            select(block: nil)
        }
        if picked != nil { requestInspector() }
    }

    var selectedSegment: LocationSegment? {
        guard let index = selectedPlace, let strip = day?.locationStrip, strip.indices.contains(index) else { return nil }
        return strip[index]
    }

    /// Ort benennen oder umbenennen (Bridge name_place) - gilt sofort, auch rückwirkend.
    func namePlace(_ name: String, segment: LocationSegment) async -> String? {
        do {
            try await backend.send("name_place", [name, segment.lat ?? NSNull(), segment.lon ?? NSNull(),
                                                   segment.name ?? NSNull(), segment.ssid ?? NSNull()])
            await loadDay(keepView: true)
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    /// Alle Blöcke des Tages zeitlich sortiert (über alle Monitore).
    var allBlocks: [Block] {
        (day?.lanes.flatMap(\.blocks) ?? []).sorted { ($0.tsStart, $0.id) < ($1.tsStart, $1.id) }
    }

    /// Pfeiltasten: zum vorigen bzw. nächsten Block - und den Ausschnitt mitziehen, wenn er hinausläuft.
    func selectNeighbor(_ step: Int) {
        let blocks = allBlocks
        guard !blocks.isEmpty else { return }
        let current = selectedBlock.flatMap { sel in blocks.firstIndex { $0.id == sel.id } }
        let index = current.map { min(max($0 + step, 0), blocks.count - 1) } ?? (step > 0 ? 0 : blocks.count - 1)
        let block = blocks[index]
        pick(.block(block))
        if let r = visibleRange, !(r.contains(block.tsStart) && r.contains(block.tsEnd)) {
            let span = r.upperBound - r.lowerBound
            let mid = (block.tsStart + block.tsEnd) / 2
            visibleRange = (mid - span / 2)...(mid + span / 2)
        }
    }

    /// Nutzungsdauer je Programm, größte zuerst. Gleichzeitig auf mehreren Monitoren zählt einmal (Vereinigung der
    /// Zeiträume), sonst käme ein Tag mit drei Monitoren auf das Dreifache.
    var usageByApp: [AppUsage] {
        var spans: [String: [(Int64, Int64)]] = [:]
        var colors: [String: String] = [:]
        for block in day?.lanes.flatMap(\.blocks) ?? [] {
            spans[block.appName, default: []].append((block.tsStart, max(block.tsEnd, block.tsStart)))
            colors[block.appName] = colors[block.appName] ?? block.color
        }
        return spans.map { app, list in
            AppUsage(name: app, ms: Self.unionLength(list), color: colors[app] ?? "#8e8e93", path: day?.appPaths?[app])
        }
        .filter { $0.ms > 0 }
        .sorted { $0.ms > $1.ms }
    }

    /// Aktive Zeit des Tages: Vereinigung aller Blöcke über alle Monitore.
    var activeMs: Int64 {
        Self.unionLength((day?.lanes.flatMap(\.blocks) ?? []).map { ($0.tsStart, max($0.tsEnd, $0.tsStart)) })
    }

    /// Länge der Vereinigung von Zeiträumen (überlappende zählen einmal).
    static func unionLength(_ spans: [(Int64, Int64)]) -> Int64 {
        var total: Int64 = 0
        var current: (Int64, Int64)?
        for span in spans.sorted(by: { $0.0 < $1.0 }) {
            if let c = current, span.0 <= c.1 {
                current = (c.0, max(c.1, span.1))
            } else {
                if let c = current { total += c.1 - c.0 }
                current = span
            }
        }
        if let c = current { total += c.1 - c.0 }
        return total
    }

    /// Tagesverlauf: je Stunde die aktiven Minuten (Vereinigung über alle Monitore, also höchstens 60), aufgeteilt
    /// nach dem Anteil der Programme in dieser Stunde. Nur belegte Stunden ±1.
    var hourly: [HourSlice] {
        guard let day else { return [] }
        let hour: Int64 = 3_600_000
        var perApp: [Int: [String: [(Int64, Int64)]]] = [:]
        var all: [Int: [(Int64, Int64)]] = [:]
        var colors: [String: String] = [:]
        for block in day.lanes.flatMap(\.blocks) {
            colors[block.appName] = colors[block.appName] ?? block.color
            var t = max(block.tsStart, day.startMs)
            let end = min(max(block.tsEnd, block.tsStart), day.endMs)
            while t < end {
                let h = Int((t - day.startMs) / hour)
                let next = min(end, day.startMs + Int64(h + 1) * hour)
                perApp[h, default: [:]][block.appName, default: []].append((t, next))
                all[h, default: []].append((t, next))
                t = next
            }
        }
        guard let first = all.keys.min(), let last = all.keys.max() else { return [] }
        var slices: [HourSlice] = []
        for h in max(0, first - 1)...min(23, last + 1) {
            guard let apps = perApp[h] else {
                slices.append(HourSlice(hour: h, app: "", minutes: 0, color: "#000000"))   // leere Stunde zeigen
                continue
            }
            let active = Double(Self.unionLength(all[h] ?? [])) / 60_000
            let parts = apps.mapValues { Double(Self.unionLength($0)) / 60_000 }
            let sum = max(parts.values.reduce(0, +), 0.0001)
            for (app, minutes) in parts {
                slices.append(HourSlice(hour: h, app: app, minutes: minutes / sum * active, color: colors[app] ?? "#8e8e93"))
            }
        }
        return slices
    }

    func showEntry(id: Int) {
        entryTask?.cancel()
        entryTask = Task {
            do {
                let loaded = try await backend.call("get_entry", [id], as: Entry?.self)
                guard !Task.isCancelled else { return }
                entry = loaded
                image = nil
                let thumb = try await backend.call("get_thumbnail", [id, 1600], as: Thumbnail?.self)
                guard !Task.isCancelled, entry?.id == id else { return }
                image = thumb?.image
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }

    func deleteEntry(_ id: Int) async {
        do {
            try await backend.send("delete_entry", [id])
            entry = nil
            image = nil
            selectedBlock = nil
            await loadDay(keepView: true)
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    // MARK: Aufnahme

    func togglePause() async {
        guard let state else { return }
        do {
            try await backend.send("set_paused", [!state.paused])
            await refreshState()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    /// Meldung an Zeitspur, z. B. "open_settings" (zeigt übergangsweise die Webseite).
    func uiEvent(_ name: String) {
        Task {
            do { try await backend.send("ui_event", [name]) } catch { errorMessage = error.localizedDescription }
        }
    }

    // MARK: Suche

    func runSearch() {
        searchTask?.cancel()
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else {
            hits = []
            searching = false
            return
        }
        searching = true
        searchTask = Task {
            try? await Task.sleep(for: .milliseconds(300))      // erst tippen lassen
            guard !Task.isCancelled else { return }
            do {
                let found = try await backend.call("search", [text], as: [SearchHit].self)
                guard !Task.isCancelled else { return }
                hits = found
            } catch {
                errorMessage = error.localizedDescription
            }
            searching = false
        }
    }

    func open(hit: SearchHit) {
        if hit.date != dayKey {
            dayKey = hit.date
            Task {
                await loadDay()
                focus(onMs: hit.tsStart)
            }
        } else {
            focus(onMs: hit.tsStart)
        }
        selectedBlock = nil
        showEntry(id: hit.id)
        requestInspector()
    }

    private func focus(onMs ms: Int64) {
        let span: Int64 = 30 * 60_000
        visibleRange = (ms - span / 2)...(ms + span / 2)
        if let block = day?.lanes.flatMap(\.blocks).first(where: { $0.tsStart <= ms && ms <= $0.tsEnd }) {
            selectedBlock = block
        }
    }

    // MARK: Hilfen

    static func isoDay(_ date: Date) -> String {
        let c = Calendar.current.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
    }

    static func date(from key: String) -> Date? {
        let parts = key.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        return Calendar.current.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
    }

    static func title(for key: String) -> String {
        guard let date = date(from: key) else { return key }
        if Calendar.current.isDateInToday(date) { return "Heute" }
        if Calendar.current.isDateInYesterday(date) { return "Gestern" }
        return date.formatted(.dateTime.weekday(.wide).day().month(.wide).locale(Locale(identifier: "de_DE")))
    }

    static func longTitle(for key: String) -> String {
        guard let date = date(from: key) else { return key }
        return date.formatted(.dateTime.weekday(.wide).day().month(.wide).year().locale(Locale(identifier: "de_DE")))
    }

    static func durationText(ms: Int64) -> String {
        let minutes = Int(ms / 60_000)
        if minutes < 60 { return "\(minutes) min" }
        return "\(minutes / 60) h \(minutes % 60) min"
    }

    static func clock(_ ms: Int64) -> String {
        let date = Date(timeIntervalSince1970: TimeInterval(ms) / 1000)
        return date.formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute(.twoDigits)
            .locale(Locale(identifier: "de_DE")))
    }
}
