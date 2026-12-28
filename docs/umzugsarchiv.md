# Umzugsarchiv (Windows → Mac)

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

## Import am Mac (noch zu bauen)

Gedacht als Ablauf, den der Import umsetzen muss:

1. Zeitspur am Mac beenden; es darf noch keine eigene `zeitspur.db` geben (sonst nachfragen, nie stillschweigend
   überschreiben – die vorhandene Datenbank vorher sichern).
2. Archiv in einen **temporären Ordner auf demselben Laufwerk** auspacken (`read_manifest_and_extract`).
3. `manifest["schema_version"]` prüfen: ist sie **neuer** als `storage.SCHEMA_VERSION`, abbrechen (Zeitspur am Mac
   aktualisieren). Ältere Stände migriert `Storage._init_schema` beim ersten Start selbst.
4. Schlüssel setzen: `key = bytes.fromhex(<key.hex>)` → `crypto.protect_key(key)` (am Mac Schlüsselbund) → als
   `key_path()` (`key.bin`) im Datenordner ablegen, genau wie `crypto.load_or_create_key` es schreibt (atomar).
5. `zeitspur.db` nach `config.data_dir()/zeitspur.db` verschieben; Rechte nur für den Benutzer (`0600`).
6. `config.yaml` übernehmen, aber **prüfen**: Windows-Eigenheiten (z. B. `db_path` mit `%LOCALAPPDATA%`, Windows-Programmnamen
   in den Ausschlusslisten wie `KeePass.*`, Plugins, die es am Mac nicht gibt) beim Laden durch `load_config`/`validate`
   gehen lassen und Unpassendes auf die Mac-Vorgaben zurücksetzen. Am besten die vorhandene Mac-Konfiguration behalten und
   nur Sinnvolles (Aufnahmeabstand, Aufbewahrung, Ausschlüsse nach Rückfrage) übernehmen.
7. Prüfen: `ReadOnlyStorage(db, key).stats()` liefert Einträge; erst dann Zeitspur starten. Temporären Ordner löschen
   (er enthält den Klartext-Schlüssel!).
8. Am Mac fehlende Dinge dem Nutzer nennen: Zugangsdaten der Plugins neu eingeben, Bildschirmaufnahme-Freigabe,
   Orte/WLAN-Zuordnungen prüfen. Die Windows-Bilder (WebP) und der erkannte Text liegen in der Datenbank und sind
   sofort durchsuchbar.

Sicherheit: Das Archiv enthält den Schlüssel zur gesamten Datenbank – nur mit starkem Passwort, nur auf eigenen
Datenträgern, nach dem Import löschen. Das Passwort steht nirgends, ohne es ist die Datei nicht zu öffnen.
