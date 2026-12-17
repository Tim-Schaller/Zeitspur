import AppKit
import Foundation

// Datenformen der Python-Bridge (zeitspur/timeline_ui/bridge.py). Felder heißen wie dort (snake_case).

struct AppState: Decodable, Sendable {
    let ready: Bool
    let firstRun: Bool
    let captureState: String
    let captureLabel: String
    let captureDetail: String
    let paused: Bool
    let today: String
    let version: String
    let screenCaptureAllowed: Bool?
    let stats: Stats?
    let laneOrder: [String]?
    let mapEnabled: Bool?

    struct Stats: Decodable, Sendable {
        let entriesToday: Int?
        let entriesTotal: Int?
        let pendingOcr: Int?
        let dbSizeMb: Double?

        enum CodingKeys: String, CodingKey {
            case entriesToday = "entries_today", entriesTotal = "entries_total", pendingOcr = "pending_ocr"
            case dbSizeMb = "db_size_mb"
        }
    }

    enum CodingKeys: String, CodingKey {
        case ready, paused, today, version, stats
        case firstRun = "first_run", captureState = "capture_state", captureLabel = "capture_label"
        case captureDetail = "capture_detail", screenCaptureAllowed = "screen_capture_allowed"
        case laneOrder = "lane_order", mapEnabled = "map_enabled"
    }

    /// Läuft die Aufnahme (auch mit geschwärzten Fenstern)?
    var isRecording: Bool { captureState == "recording" || captureState == "excluded" }
}

struct Day: Decodable, Sendable {
    let date: String
    let startMs: Int64
    let endMs: Int64
    let lanes: [Lane]
    let events: [DayEvent]
    let totalEntries: Int
    let activeMs: Int64
    let firstMs: Int64?
    let lastMs: Int64?
    /// Programm -> .app-Paket (nur Mac) für die echten App-Symbole.
    let appPaths: [String: String]?
    let locationStrip: [LocationSegment]

    enum CodingKeys: String, CodingKey {
        case date, lanes, events
        case startMs = "start_ms", endMs = "end_ms", totalEntries = "total_entries", activeMs = "active_ms"
        case firstMs = "first_ms", lastMs = "last_ms", appPaths = "app_paths", locationStrip = "location_strip"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        date = try c.decode(String.self, forKey: .date)
        startMs = try c.decode(Int64.self, forKey: .startMs)
        endMs = try c.decode(Int64.self, forKey: .endMs)
        lanes = try c.decode([Lane].self, forKey: .lanes)
        events = try c.decodeIfPresent([DayEvent].self, forKey: .events) ?? []
        totalEntries = try c.decode(Int.self, forKey: .totalEntries)
        activeMs = try c.decode(Int64.self, forKey: .activeMs)
        firstMs = try c.decodeIfPresent(Int64.self, forKey: .firstMs)
        lastMs = try c.decodeIfPresent(Int64.self, forKey: .lastMs)
        appPaths = try c.decodeIfPresent([String: String].self, forKey: .appPaths)
        locationStrip = try c.decodeIfPresent([LocationSegment].self, forKey: .locationStrip) ?? []
    }
}

/// Ein Abschnitt der Standort-Spur: Aufenthalt, Fahrt oder unbekannt (location.segment_dict).
struct LocationSegment: Decodable, Sendable, Equatable {
    let kind: String
    let tsStart: Int64
    let tsEnd: Int64
    let realStart: Int64
    let realEnd: Int64
    let label: String
    let name: String?
    let startLabel: String
    let endLabel: String
    let startsBefore: Bool
    let endsAfter: Bool
    let durationLabel: String
    let sources: [String]
    let inferred: [[Int64]]
    let inferredLabel: String
    let fullyInferred: Bool
    let lat: Double?
    let lon: Double?
    let coordsLabel: String?
    let ssid: String?
    let addresses: [String]?
    let from: String?
    let to: String?
    let route: String?
    let mode: String?
    let distanceLabel: String?
    let path: [[Double]]?

    enum CodingKeys: String, CodingKey {
        case kind, label, name, sources, inferred, lat, lon, ssid, addresses, from, to, route, mode, path
        case tsStart = "ts_start", tsEnd = "ts_end", realStart = "real_start", realEnd = "real_end"
        case startLabel = "start_label", endLabel = "end_label", startsBefore = "starts_before"
        case endsAfter = "ends_after", durationLabel = "duration_label", inferredLabel = "inferred_label"
        case fullyInferred = "fully_inferred", coordsLabel = "coords_label", distanceLabel = "distance_label"
    }

    /// "08:20–16:40", über Tagesgrenzen "bis 07:40" / "ab 21:30" / "ganztags".
    var span: String {
        if startsBefore && endsAfter { return "ganztags" }
        if startsBefore { return "bis \(endLabel)" }
        if endsAfter { return "ab \(startLabel)" }
        return "\(startLabel)–\(endLabel)"
    }

    var modeIcon: String {
        ["car": "🚗", "bike": "🚲", "walk": "🚶", "train": "🚆", "flight": "✈", "boat": "⛴"][mode ?? ""] ?? ""
    }

    /// Farbe wie in der Webseite: Orte nach Namen (stabil), Fahrten orange, unbekannt grau.
    var colorHex: String {
        switch kind {
        case "stay":
            guard let name, !name.isEmpty else { return "#7c8798" }
            let palette = ["#0f8a6a", "#2f6fed", "#7b3ff2", "#c2255c", "#0b7285", "#5c940d", "#9c36b5", "#1864ab"]
            var h: UInt32 = 0
            for scalar in name.lowercased().unicodeScalars { h = h &* 31 &+ scalar.value }
            return palette[Int(h % UInt32(palette.count))]
        case "trip": return "#e8890c"
        default: return "#6b7280"
        }
    }
}

struct Lane: Decodable, Sendable, Identifiable {
    let monitorId: Int
    let blocks: [Block]
    var id: Int { monitorId }

    enum CodingKeys: String, CodingKey {
        case blocks
        case monitorId = "monitor_id"
    }
}

struct Block: Decodable, Sendable, Identifiable, Equatable {
    let id: Int
    let ids: [Int]
    let tsStart: Int64
    let tsEnd: Int64
    let processName: String
    let windowTitle: String
    let count: Int
    let ocrPending: Int
    let color: String
    let textColor: String

    enum CodingKeys: String, CodingKey {
        case id, ids, count, color
        case tsStart = "ts_start", tsEnd = "ts_end", processName = "process_name", windowTitle = "window_title"
        case ocrPending = "ocr_pending", textColor = "text_color"
    }

    var appName: String { processName.isEmpty ? "Unbekannt" : processName }
}

struct DayEvent: Decodable, Sendable, Identifiable, Equatable {
    let id: Int
    let source: String
    let sourceLabel: String
    let lane: String?
    let category: String?
    let categoryLabel: String?
    let directionLabel: String?
    let tsStart: Int64
    let tsEnd: Int64
    let subject: String
    let location: String?
    let organizer: String?
    let attendees: String?
    let color: String
    let startLabel: String
    let endLabel: String
    let durationLabel: String

    enum CodingKeys: String, CodingKey {
        case id, source, lane, category, subject, location, organizer, attendees, color
        case sourceLabel = "source_label", categoryLabel = "category_label", directionLabel = "direction_label"
        case tsStart = "ts_start", tsEnd = "ts_end", startLabel = "start_label"
        case endLabel = "end_label", durationLabel = "duration_label"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        source = try c.decode(String.self, forKey: .source)
        sourceLabel = try c.decode(String.self, forKey: .sourceLabel)
        lane = try c.decodeIfPresent(String.self, forKey: .lane)
        category = try c.decodeIfPresent(String.self, forKey: .category)
        categoryLabel = try c.decodeIfPresent(String.self, forKey: .categoryLabel)
        directionLabel = try c.decodeIfPresent(String.self, forKey: .directionLabel)
        tsStart = try c.decode(Int64.self, forKey: .tsStart)
        tsEnd = try c.decode(Int64.self, forKey: .tsEnd)
        subject = try c.decode(String.self, forKey: .subject)
        location = try c.decodeIfPresent(String.self, forKey: .location)
        organizer = try c.decodeIfPresent(String.self, forKey: .organizer)
        // Teilnehmer: in der Datenbank "; "-getrennter Text - zur Sicherheit auch als Liste lesbar
        if let text = try? c.decodeIfPresent(String.self, forKey: .attendees) {
            attendees = text
        } else if let list = try? c.decodeIfPresent([String].self, forKey: .attendees) {
            attendees = list.joined(separator: "; ")
        } else {
            attendees = nil
        }
        color = try c.decode(String.self, forKey: .color)
        startLabel = try c.decode(String.self, forKey: .startLabel)
        endLabel = try c.decode(String.self, forKey: .endLabel)
        durationLabel = try c.decode(String.self, forKey: .durationLabel)
    }

    var laneName: String { (lane?.isEmpty == false ? lane : nil) ?? "Termine" }
}

struct Entry: Decodable, Sendable, Identifiable {
    let id: Int
    let tsStart: Int64
    let tsEnd: Int64
    let monitorId: Int
    let processName: String
    let windowTitle: String
    let width: Int
    let height: Int
    let ocrText: String?
    let ocrStatusLabel: String
    let startLabel: String
    let endLabel: String
    let date: String
    let durationLabel: String
    let prevId: Int?
    let nextId: Int?

    enum CodingKeys: String, CodingKey {
        case id, width, height, date
        case tsStart = "ts_start", tsEnd = "ts_end", monitorId = "monitor_id", processName = "process_name"
        case windowTitle = "window_title", ocrText = "ocr_text", ocrStatusLabel = "ocr_status_label"
        case startLabel = "start_label", endLabel = "end_label", durationLabel = "duration_label"
        case prevId = "prev_id", nextId = "next_id"
    }
}

struct Thumbnail: Decodable, Sendable {
    let entryId: Int
    let width: Int
    let height: Int
    let dataUri: String

    enum CodingKeys: String, CodingKey {
        case width, height
        case entryId = "entry_id", dataUri = "data_uri"
    }

    /// WebP oder JPEG aus der data:-Adresse - ImageIO dekodiert beides.
    var image: NSImage? {
        guard let comma = dataUri.firstIndex(of: ","),
              let data = Data(base64Encoded: String(dataUri[dataUri.index(after: comma)...])) else { return nil }
        return NSImage(data: data)
    }
}

struct SearchHit: Decodable, Sendable, Identifiable {
    let id: Int
    let tsStart: Int64
    let processName: String
    let windowTitle: String
    let date: String
    let timeLabel: String
    let snippet: String

    enum CodingKeys: String, CodingKey {
        case id, date, snippet
        case tsStart = "ts_start", processName = "process_name", windowTitle = "window_title"
        case timeLabel = "time_label"
    }
}

struct AppUsage: Identifiable, Sendable {
    let name: String
    let ms: Int64
    let color: String
    var path: String?
    var id: String { name }
}

/// Minuten eines Programms in einer Stunde - für den Tagesverlauf.
struct HourSlice: Identifiable, Sendable {
    let hour: Int
    let app: String
    let minutes: Double
    let color: String
    var id: String { "\(hour)|\(app)" }
}

/// Anzeigename: Windows-Daten heißen "WINWORD.EXE" - ohne Endung und nicht in Großbuchstaben.
func displayName(_ name: String) -> String {
    var n = name
    if n.lowercased().hasSuffix(".exe") { n = String(n.dropLast(4)) }
    if n == n.uppercased(), n.count > 3 { n = n.capitalized }
    return n.isEmpty ? "Unbekannt" : n
}

extension NSColor {
    /// "#rrggbb" aus der Bridge.
    convenience init(hex: String) {
        var value: UInt64 = 0
        Scanner(string: hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))).scanHexInt64(&value)
        self.init(srgbRed: CGFloat((value >> 16) & 0xFF) / 255, green: CGFloat((value >> 8) & 0xFF) / 255,
                  blue: CGFloat(value & 0xFF) / 255, alpha: 1)
    }
}
