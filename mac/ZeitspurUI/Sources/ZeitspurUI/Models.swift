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

    enum CodingKeys: String, CodingKey {
        case date, lanes, events
        case startMs = "start_ms", endMs = "end_ms", totalEntries = "total_entries", activeMs = "active_ms"
        case firstMs = "first_ms", lastMs = "last_ms", appPaths = "app_paths"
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

struct DayEvent: Decodable, Sendable, Identifiable {
    let id: Int
    let source: String
    let sourceLabel: String
    let lane: String?
    let tsStart: Int64
    let tsEnd: Int64
    let subject: String
    let location: String?
    let color: String
    let startLabel: String
    let endLabel: String
    let durationLabel: String

    enum CodingKeys: String, CodingKey {
        case id, source, lane, subject, location, color
        case sourceLabel = "source_label", tsStart = "ts_start", tsEnd = "ts_end", startLabel = "start_label"
        case endLabel = "end_label", durationLabel = "duration_label"
    }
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
