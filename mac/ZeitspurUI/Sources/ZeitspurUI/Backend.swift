import Foundation

/// Fehler aus Zeitspur (Python) - die Meldung ist schon deutsch und für Menschen geschrieben.
struct BackendError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

/// Verbindung zur Python-Seite (zeitspur/macnative.py). Python stellt ein Objekt mit der Methode
/// `callJSON:args:` bereit: Methodenname der Bridge plus Argumente als JSON-Liste hinein, JSON-Umschlag
/// `{"result": ...}` oder `{"error": "..."}` zurück. Dieselben Methoden benutzte bisher die Webseite.
final class Backend: @unchecked Sendable {
    private let target: NSObject
    private let queue = DispatchQueue(label: "zeitspur.backend", qos: .userInitiated, attributes: .concurrent)

    init(target: NSObject) {
        self.target = target
    }

    /// Blockiert bis zur Antwort - deshalb nur aus `queue` heraus aufrufen, nie im Hauptthread.
    private func callRaw(_ method: String, _ args: [Any]) throws -> Data {
        let argData = try JSONSerialization.data(withJSONObject: args)
        let argString = String(decoding: argData, as: UTF8.self)
        let selector = NSSelectorFromString("callJSON:args:")
        guard let raw = target.perform(selector, with: method as NSString, with: argString as NSString)?
            .takeUnretainedValue() as? String else {
            throw BackendError(message: "Zeitspur hat nicht geantwortet.")
        }
        guard let envelope = try JSONSerialization.jsonObject(with: Data(raw.utf8)) as? [String: Any] else {
            throw BackendError(message: "Unerwartete Antwort von Zeitspur.")
        }
        if let message = envelope["error"] as? String {
            throw BackendError(message: message)
        }
        return try JSONSerialization.data(withJSONObject: envelope["result"] ?? NSNull(),
                                          options: [.fragmentsAllowed])
    }

    func call<T: Decodable & Sendable>(_ method: String, _ args: [Any] = [], as type: T.Type) async throws -> T {
        nonisolated(unsafe) let args = args
        return try await withCheckedThrowingContinuation { continuation in
            queue.async {
                do {
                    let data = try self.callRaw(method, args)
                    continuation.resume(returning: try JSONDecoder().decode(T.self, from: data))
                } catch {
                    continuation.resume(throwing: error)
                }
            }
        }
    }

    /// Für Aufrufe, deren Ergebnis die Oberfläche nicht braucht.
    func send(_ method: String, _ args: [Any] = []) async throws {
        _ = try await call(method, args, as: JSONValue.self)
    }
}

/// Beliebiger JSON-Wert - für Antworten, deren Form die Oberfläche nicht auswertet.
enum JSONValue: Decodable, Sendable {
    case null, bool(Bool), number(Double), string(String), array([JSONValue]), object([String: JSONValue])

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let v = try? c.decode(Bool.self) { self = .bool(v) }
        else if let v = try? c.decode(Double.self) { self = .number(v) }
        else if let v = try? c.decode(String.self) { self = .string(v) }
        else if let v = try? c.decode([JSONValue].self) { self = .array(v) }
        else { self = .object(try c.decode([String: JSONValue].self)) }
    }
}
