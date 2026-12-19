// Fokusfilter für Zeitspur. In den Systemeinstellungen (Fokus › Fokusfilter › Filter hinzufügen › Zeitspur) lässt
// sich je Fokus festlegen, ob die Aufnahme pausiert oder ob sie erlaubt ist (für „Nur in einem Fokus aufnehmen“).
//
// macOS startet diese Erweiterung bei jedem Wechsel eines Fokus mit diesem Filter und ruft perform() auf: beim
// Einschalten mit dem gewählten Wert, beim Ausschalten ohne. Die Erweiterung legt den Stand als Darwin-Zustandswert
// ab und meldet die Änderung; Zeitspur liest ihn in seinem Aufnahmetakt (zeitspur/macfocus.py). Sie schreibt keine
// Dateien und braucht kein Netz (Sandbox), sie läuft nur für die Millisekunden des Wechsels.
//
// Ad hoc signiert liefert macOS dem Filter keine Werte (geprüft unter macOS 27.3): Die Erweiterung braucht eine
// Signatur mit Team-ID, etwa „Apple Development“ - siehe build_mac.sh.
import AppIntents
import ExtensionFoundation
import notify

/// Name und Werte teilt sich die Erweiterung mit zeitspur/macfocus.py - nur gemeinsam ändern.
let fokusMeldung = "io.github.tim-schaller.Zeitspur.fokus"

enum FokusZustand: UInt64 {
    case frei = 1        // kein Fokus mit diesem Filter an
    case pausieren = 2
    case aufnehmen = 3
}

@main
struct ZeitspurFokusErweiterung: AppIntentsExtension {}

enum Aufnahme: String, AppEnum {
    // Die Rohwerte speichert macOS mit jedem eingerichteten Filter - nie umbenennen, nur ergänzen.
    case pausieren
    case aufnehmen

    static var typeDisplayRepresentation: TypeDisplayRepresentation { "Aufnahme" }
    static var caseDisplayRepresentations: [Aufnahme: DisplayRepresentation] {
        [.pausieren: "Pausieren", .aufnehmen: "Erlauben"]
    }
}

struct ZeitspurFokusFilter: SetFocusFilterIntent {
    static var title: LocalizedStringResource { "Zeitspur-Aufnahme" }
    static var description: IntentDescription? {
        "Pausiert die Aufnahme, solange dieser Fokus an ist. Oder erlaubt sie, wenn Zeitspur nur in einem Fokus aufnehmen soll."
    }

    @Parameter(title: "Aufnahme")
    var aufnahme: Aufnahme?

    var displayRepresentation: DisplayRepresentation {
        switch aufnahme {
        case .pausieren: "Aufnahme pausieren"
        case .aufnehmen: "Aufnahme erlauben"
        case nil: "Aufnahme wählen"
        }
    }

    func perform() async throws -> some IntentResult {
        // Nur Zustand setzen und melden: Das darf macOS beliebig oft wiederholen.
        switch aufnahme {
        case .pausieren: melde(.pausieren)
        case .aufnehmen: melde(.aufnehmen)
        case nil: melde(.frei)
        }
        return .result()
    }
}

/// Legt den Zustand ab und meldet ihn. Der Wert bleibt bei macOS erhalten, solange Zeitspur die Meldung abonniert
/// hat; läuft Zeitspur nicht, geht er verloren, und Zeitspur arbeitet mit dem zuletzt gemerkten Stand weiter.
func melde(_ zustand: FokusZustand) {
    var token: Int32 = 0
    guard notify_register_check(fokusMeldung, &token) == NOTIFY_STATUS_OK else { return }
    notify_set_state(token, zustand.rawValue)
    notify_post(fokusMeldung)
    notify_cancel(token)
}
