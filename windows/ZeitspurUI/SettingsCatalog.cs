namespace Zeitspur.UI;

/// <summary>Art eines Einstellungsfelds - bestimmt das Bedienelement und wie der Wert an save_config geht.</summary>
public enum FieldKind { Integer, Number, OptionalNumber, Text, Bool, Lines, Choice, DatabasePath }

/// <summary>Ein Einstellungsfeld mit denselben Schlüsseln wie config.yaml (Bridge get_config/save_config).</summary>
public sealed record SettingField(string Key, string Label, FieldKind Kind, string Help = "",
                                  double Min = double.MinValue, double Max = double.MaxValue, double Step = 1,
                                  string Placeholder = "", (string Value, string Label)[]? Options = null);

public sealed record SettingSection(string Title, SettingField[] Fields, string Footer = "");

/// <summary>Eine Seite der Navigation. Feature: nur, wenn diese Ausgabe es kann (edition.features()).</summary>
public sealed record SettingPage(string Title, string Glyph, SettingSection[] Sections, string? Feature = null,
                                 bool Actions = false);

/// <summary>
/// Die Einstellungen für Windows. Felder und Grenzen wie in der Webseite (timeline_ui/app.js, FIELDS) und in
/// config.validate(); die Texte sind für Windows geschrieben.
/// </summary>
public static class SettingsCatalog
{
    public static readonly SettingPage[] Pages =
    [
        new("Allgemein", "\uE713",
        [
            new("Start",
            [
                new("autostart", "Beim Anmelden bei Windows starten", FieldKind.Bool,
                    "Legt einen Autostart-Eintrag nur für dein Benutzerkonto an (keine Administratorrechte). Zeitspur startet dann im Infobereich, die Aufnahme beginnt kurz verzögert."),
            ]),
            new("Termine und Anrufe",
            [
                new("events_sync_minutes", "Abgleich alle (Minuten)", FieldKind.Integer, Min: 1, Max: 1440),
                new("events_window_days", "Zeitraum (± Tage)", FieldKind.Integer, Min: 1, Max: 90),
            ], "Wie oft Zeitspur Kalender, Anrufe und die anderen Plugins abgleicht."),
            new("Protokoll",
            [
                new("log_level", "Protokollstufe", FieldKind.Choice, Options:
                [
                    ("INFO", "Normal"), ("WARNING", "Nur Warnungen"), ("ERROR", "Nur Fehler"),
                    ("DEBUG", "Ausführlich (nach Neustart)"),
                ]),
            ]),
        ], Actions: true),
        new("Aufnahme", "\uE7F4",
        [
            new("Bildschirm",
            [
                new("capture_interval_seconds", "Aufnahme alle (Sekunden)", FieldKind.Integer,
                    "Wie oft der Bildschirm geprüft wird. Unveränderte Bilder werden nicht erneut gespeichert.", 2, 60),
                new("change_threshold", "Änderungsschwelle", FieldKind.Number,
                    "Anteil der Bildpunkte, die sich ändern müssen, damit ein neues Bild gespeichert wird (0,01 = 1 %).", 0, 1, 0.001),
                new("max_block_minutes", "Spätestens neues Bild nach (Minuten)", FieldKind.Integer, Min: 1, Max: 240),
            ]),
            new("Pausen",
            [
                new("idle_pause_minutes", "Pause ohne Eingaben nach (Minuten)", FieldKind.Integer,
                    "Ohne Maus und Tastatur pausiert die Aufnahme von selbst.", 1, 240),
                new("pause_while_gaming", "Beim Spielen pausieren", FieldKind.Bool,
                    "Solange ein Spiel vorn ist, nimmt Zeitspur nichts auf – kein Speicherplatz für Spielbilder, keine Rechenzeit, die dem Spiel fehlt."),
                new("min_free_disk_gb", "Pause unter freiem Speicher (GB)", FieldKind.Number, Min: 0, Max: 10000, Step: 0.5),
            ]),
            new("Fokus",
            [
                new("pause_in_focus", "Während einer Fokus-Sitzung pausieren", FieldKind.Bool,
                    "Solange in Windows eine Fokus-Sitzung läuft, nimmt Zeitspur nichts auf."),
                new("record_only_in_focus", "Nur während einer Fokus-Sitzung aufnehmen", FieldKind.Bool,
                    "Zeitspur nimmt nur auf, solange eine Fokus-Sitzung läuft – etwa nur bei konzentrierter Arbeit."),
            ], "Fokus-Sitzungen startest du in Windows unter Einstellungen › System › Fokus oder in der Uhr-App. Ohne Fokus-Funktion (Windows 10) gelten beide Schalter nicht."),
        ]),
        new("Speicher", "\uEDA2",
        [
            new("Aufbewahrung",
            [
                new("retention_days", "Aufbewahren (Tage)", FieldKind.Integer,
                    "Ältere Einträge werden täglich gelöscht und der Platz freigegeben.", 1, 3650),
                new("max_db_size_gb", "Höchstens (GB)", FieldKind.Number,
                    "Wird es mehr, fallen die ältesten Tage zuerst weg.", 0.1, 10000, 0.1),
            ]),
            new("Bilder",
            [
                new("max_image_width", "Größte Bildbreite (Pixel)", FieldKind.Integer,
                    "Größere Bildschirmfotos werden vor dem Speichern verkleinert. Kleinere Werte sparen viel Platz.", 640, 7680),
                new("webp_quality", "Bildqualität (30–95)", FieldKind.Integer, Min: 30, Max: 95),
            ]),
            new("Datenbank",
            [
                new("db_path", "Speicherort", FieldKind.DatabasePath),
            ], "Verschlüsselt (AES-256), der Schlüssel ist an dein Windows-Konto gebunden. Ein neuer Ort gilt nach einem Neustart von Zeitspur."),
        ]),
        new("Texterkennung", "\uE8D2",
        [
            new("Erkennung",
            [
                new("ocr_language", "Sprachen", FieldKind.Text, "Tesseract-Kürzel mit + verbunden, z. B. deu+eng (nach Neustart).", Placeholder: "deu+eng"),
                new("ocr_psm", "Seitenaufteilung", FieldKind.Choice, "Nach Neustart.", Options:
                [
                    ("3", "Automatisch (Standard)"), ("4", "Spalten"), ("6", "Ein Textblock"),
                    ("11", "Verstreuter Text"), ("12", "Verstreut mit Ausrichtung"),
                ]),
                new("ocr_min_confidence", "Mindestsicherheit (%)", FieldKind.Integer,
                    "Unsichere Wörter werden verworfen (nach Neustart).", 0, 100),
            ], "Tesseract erkennt den Text auf diesem PC – nichts verlässt den Rechner."),
        ]),
        new("Datenschutz", "\uE72E",
        [
            new("Ausgeschlossene Programme",
            [
                new("excluded_process_regex", "Programme", FieldKind.Lines, Placeholder: "z. B. KeePass.*"),
            ], "Ein Muster je Zeile (regulärer Ausdruck, Groß-/Kleinschreibung egal). Ist eines dieser Programme vorn, wird nicht aufgenommen."),
            new("Ausgeschlossene Fenstertitel",
            [
                new("excluded_title_regex", "Fenstertitel", FieldKind.Lines, Placeholder: ".*Banking.*"),
            ], "z. B. .*Inkognito.* oder .*Banking.*"),
        ]),
        new("Orte", "\uE707",
        [
            new("Karte",
            [
                new("map_enabled", "Orte auf der Karte zeigen", FieldKind.Bool,
                    "Nur dafür lädt Zeitspur Kartenkacheln aus dem Internet – der Kachel-Server erfährt, welche Gegend du ansiehst. Standardmäßig aus."),
                new("map_tile_url", "Kachel-Adresse", FieldKind.Text,
                    "Nur ändern, wenn du einen eigenen Kachel-Server betreibst. Muss https sein und {z}/{x}/{y} enthalten."),
            ]),
            new("Bekannte Orte",
            [
                new("known_places", "Orte", FieldKind.Lines, Placeholder: "Büro;52.5163;13.3777;200"),
            ], "Macht aus Koordinaten Namen. Je Zeile: Name;Breite;Länge (optional ;Radius in Metern)."),
            new("Startpunkt der Karte",
            [
                new("map_home_label", "Name", FieldKind.Text, Placeholder: "z. B. Büro"),
                new("map_home_lat", "Breite", FieldKind.OptionalNumber, Min: -90, Max: 90, Step: 0.0001),
                new("map_home_lon", "Länge", FieldKind.OptionalNumber, Min: -180, Max: 180, Step: 0.0001),
                new("map_home_zoom", "Zoomstufe", FieldKind.Integer, "15 zeigt die nähere Umgebung, 17 die einzelne Straße.", 1, 19),
            ], "Ein benannter Startpunkt zählt automatisch als bekannter Ort. Ohne Breite und Länge zeigt die Karte ganz Deutschland."),
        ], Feature: "locations"),
        new("Updates", "\uE895",
        [
            new("Installation",
            [
                new("auto_update", "Updates automatisch installieren", FieldKind.Bool,
                    "Neue Versionen werden im Hintergrund geladen, auf ihre Signatur geprüft und installiert, sobald der PC eine Weile nicht benutzt wird."),
                new("update_idle_minutes", "Installieren nach Leerlauf von (Minuten)", FieldKind.Integer,
                    "So lange dürfen Maus und Tastatur unbenutzt sein, bevor ein Update installiert wird.", 1, 240),
            ]),
        ], Feature: "updates"),
    ];
}
