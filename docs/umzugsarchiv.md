# Umzugsarchiv (Windows ↔ Mac)

In der Oberfläche: Einstellungen → **Umzug auf einen anderen Rechner** (siehe README), in der Ersteinrichtung
**Daten von einem anderen Rechner übernehmen**. Dieses Dokument beschreibt Format und Skripte dahinter.

Der ganze Zeitspur-Bestand (Datenbank, Schlüssel, Einstellungen) als **eine** passwortgeschützte Datei. Nötig, weil
die Datenbank allein nichts nützt: ihr Schlüssel (`key.bin`) ist an das Benutzerkonto gebunden (Windows-DPAPI bzw.
Mac-Schlüsselbund) und lässt sich auf einem anderen Rechner nicht entschlüsseln.

## Archiv erzeugen (Windows)

Im Repo-Ordner, mit der Projekt-Umgebung, unter demselben Windows-Konto wie Zeitspur. Zeitspur darf weiterlaufen.

```powershell
.\.venv\Scripts\python.exe tools\export_archiv.py "D:\Zeitspur-Umzug.zeitspur-archiv"
```

Das Passwort wird abgefragt (mindestens 8 Zeichen). Ohne Zielangabe landet die Datei in `Downloads`. Platzbedarf auf dem
Ziel-Laufwerk: etwa die doppelte Größe der Datenbank (Zwischenkopie + Archiv); mit `--work-dir` lässt sich die
Zwischenkopie auf ein anderes Laufwerk legen. Die Archivdatei ist so groß wie die Datenbank (Bilder sind schon
komprimiert, deshalb keine weitere Komprimierung).

**Nicht enthalten:** Zugangsdaten der Plugins (`*_credentials.bin`, `plugins/*.bin`). Sie sind an das Windows-Konto
gebunden und werden am Mac neu eingegeben.

## Format `ZSARCH1`

Vollständig beschrieben und umgesetzt in [`zeitspur/archive.py`](../zeitspur/archive.py) (Kopfkommentar). Kurz: Kopf mit
scrypt-Parametern, danach AES-256-GCM-Chunks (1 MiB), die zusammen einen TAR-Strom ergeben; abgeschnittene oder
veränderte Archive werden erkannt. Inhalt des TAR: `manifest.json`, `key.hex` (Rohschlüssel, 64 Hex-Zeichen),
`zeitspur.db` (SQLCipher, mit diesem Schlüssel verschlüsselt), `config.yaml`.

Zum Lesen reicht eine Zeile – dieselbe Datei `archive.py` läuft auch am Mac (braucht nur `cryptography`):

```python
manifest = archive.read_manifest_and_extract(Pfad_zum_Archiv, passwort, zielordner)
```

## Archiv einspielen (Windows und Mac)

`zeitspur.archive.import_archive` macht den ganzen Import, plattformunabhängig; `tools/import_archiv.py` ist die
Kommandozeile dazu. Zeitspur vorher **beenden**.

```powershell
.\.venv\Scripts\python.exe tools\import_archiv.py "D:\Zeitspur-Umzug.zeitspur-archiv"
```
```bash
.venv/bin/python tools/import_archiv.py ~/Downloads/Zeitspur-Umzug.zeitspur-archiv
```

Aus der laufenden App heraus (`archive.stage_import`) wird das Archiv nur geprüft und nach `<Datenordner>/.import-pending`
vorbereitet; `archive.apply_pending_import` spielt es beim nächsten Start ein, bevor die Datenbank geöffnet wird
(`App.bootstrap`). Der Klartext-Schlüssel liegt dabei nie auf der Platte, nur schon neu verpackt. Der Neustart nach
dem Vorbereiten geschieht unter Windows selbst (`--after-pid` wartet, bis der alte Prozess weg ist); am Mac beendet sich
Zeitspur nur und wird von Hand gestartet.

Was der Import tut:

1. Entpackt in einen temporären Ordner **im Datenordner** (gleiches Laufwerk; er enthält den Schlüssel im Klartext und
   wird am Ende immer gelöscht, auch bei Fehlern).
2. Prüft, **bevor** er etwas verändert: Passwort/Archiv in Ordnung, `schema_version` nicht neuer als
   `storage.SCHEMA_VERSION` (sonst Zeitspur aktualisieren), Datenbank mit dem Schlüssel lesbar, Schlüsselschutz
   dieses Rechners funktioniert. Bei einem Fehler bleibt der Datenordner unverändert.
3. Packt den Schlüssel mit dem Schutz dieses Rechners neu ein (`crypto.protect_key`: Windows-DPAPI bzw.
   Mac-Schlüsselbund) und schreibt `key.bin`.
4. Verschiebt `zeitspur.db` an die richtige Stelle (am Mac mit Rechten `0600`).
5. Einstellungen: gibt es noch keine `config.yaml`, wird die aus dem Archiv übernommen, sonst bleibt die vorhandene und
   die aus dem Archiv liegt als `config.aus-archiv.yaml` daneben. Mit `--keine-einstellungen` wird sie ignoriert.
   Zwischen Windows und Mac passt nicht alles (Windows-Programmnamen in den Ausschlusslisten, Plugins, die es dort nicht
   gibt): am Mac die Mac-Einstellungen behalten und nur Passendes aus `config.aus-archiv.yaml` übernehmen.
6. Liegt schon eine Datenbank im Datenordner, bricht der Import ab. Mit `--replace` wird sie samt `key.bin` als
   `*.vor-import-<Zeitstempel>` beiseitegelegt – nichts wird gelöscht.

Danach: Zugangsdaten der Plugins neu eingeben (nicht im Archiv), am Mac die Bildschirmaufnahme-Freigabe erteilen, Orte
und WLAN-Zuordnungen prüfen. Bilder und erkannter Text stecken in der Datenbank und sind sofort durchsuchbar.

Sicherheit: Das Archiv enthält den Schlüssel zur gesamten Datenbank – nur mit starkem Passwort, nur auf eigenen
Datenträgern, nach dem Import löschen. Das Passwort steht nirgends, ohne es ist die Datei nicht zu öffnen.
