"""Umzugsarchiv: den ganzen Zeitspur-Bestand passwortgeschuetzt in EINE Datei packen (und wieder auspacken).

Gedacht fuer den Wechsel auf einen anderen Rechner (Windows -> Mac). Die Datenbank selbst laesst sich nicht
einfach kopieren: ihr Schluessel steckt in key.bin und ist an das Benutzerkonto gebunden (DPAPI bzw.
Schluesselbund). Das Archiv enthaelt deshalb den Rohschluessel - und ist als Ganzes mit einem Passwort verschluesselt.

Format "ZSARCH1" (alle Zahlen big-endian):

    MAGIC      8 Byte   b"ZSARCH1\\n"
    HEADERLEN  4 Byte   Laenge des Kopfes
    HEADER     JSON (UTF-8): {"format": 1, "kdf": {"name": "scrypt", "salt": <base64>, "n": 131072, "r": 8, "p": 1},
                              "chunk_size": 1048576, "nonce_prefix": <base64, 4 Byte>}
    CHUNKS     wiederholt:  4 Byte Laenge L, dann L Byte AES-256-GCM-Chiffrat (inkl. 16 Byte Tag)

    Schluessel  = scrypt(Passwort als UTF-8, salt, n, r, p) -> 32 Byte
    Nonce       = nonce_prefix (4 Byte) + Chunk-Zaehler (8 Byte, ab 0)
    AAD         = MAGIC + HEADERLEN + HEADER + (b"\\x01" beim letzten Chunk, sonst b"\\x00")
    Der letzte Chunk traegt das Ende-Kennzeichen: ein abgeschnittenes Archiv wird dadurch erkannt.
    Klartext aller Chunks hintereinander = ein TAR-Strom (unkomprimiert, die Bilder sind schon komprimiert) mit:

        manifest.json   {"format": 1, "app_version", "schema_version", "created", "source_platform", "db_bytes",
                         "key_file": "key.hex", "db_file": "zeitspur.db", "config_file": "config.yaml" | null,
                         "not_included": [...]}
        key.hex         der 256-Bit-Datenbankschluessel als 64 Hex-Zeichen (SQLCipher-Raw-Key, kein PBKDF2)
        zeitspur.db     konsistenter, weiter mit key.hex verschluesselter SQLCipher-Stand (VACUUM INTO)
        config.yaml     die Einstellungen (falls vorhanden)

NICHT enthalten: Zugangsdaten der Plugins (*_credentials.bin, plugins/*.bin) - sie sind an das Windows-Konto
gebunden und werden am neuen Rechner neu eingegeben.
"""
from __future__ import annotations

import base64
import io
import json
import os
import struct
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import __version__

MAGIC = b"ZSARCH1\n"
FORMAT = 1
CHUNK_SIZE = 1024 * 1024
MAX_HEADER = 64 * 1024
MAX_CHUNK = CHUNK_SIZE + 1024
SCRYPT_N = 2 ** 17
SCRYPT_R = 8
SCRYPT_P = 1
MIN_PASSWORD = 8
SUFFIX = ".zeitspur-archiv"

DB_NAME = "zeitspur.db"
KEY_NAME = "key.hex"
CONFIG_NAME = "config.yaml"
MANIFEST_NAME = "manifest.json"
NOT_INCLUDED = ["Zugangsdaten der Plugins (Dawarich, Teams, Langdock ...): am neuen Rechner neu eingeben"]

Progress = Callable[[str, int, int], None]


class ArchiveError(Exception):
    """Archiv unlesbar, beschaedigt oder Passwort falsch."""


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(password.encode("utf-8"))


def _chunk_nonce(prefix: bytes, counter: int) -> bytes:
    return prefix + struct.pack(">Q", counter)


class _EncryptingWriter(io.RawIOBase):
    """Nimmt Klartext entgegen und schreibt ihn als verschluesselte Chunks in eine Datei."""

    def __init__(self, out, aead: AESGCM, nonce_prefix: bytes, aad_base: bytes):
        self._out, self._aead, self._prefix, self._aad = out, aead, nonce_prefix, aad_base
        self._buf = bytearray()
        self._counter = 0
        self._pending: bytes | None = None   # letzter voller Chunk: erst beim naechsten Aufruf klar, ob er der letzte ist

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        self._buf += data
        while len(self._buf) >= CHUNK_SIZE:
            chunk = bytes(self._buf[:CHUNK_SIZE])
            del self._buf[:CHUNK_SIZE]
            self._emit_pending(final=False)
            self._pending = chunk
        return len(data)

    def _emit_pending(self, final: bool) -> None:
        if self._pending is None:
            return
        self._seal(self._pending, final)
        self._pending = None

    def _seal(self, plain: bytes, final: bool) -> None:
        ct = self._aead.encrypt(_chunk_nonce(self._prefix, self._counter), plain, self._aad + (b"\x01" if final else b"\x00"))
        self._out.write(struct.pack(">I", len(ct)))
        self._out.write(ct)
        self._counter += 1

    def finish(self) -> None:
        """Schreibt den Rest; der allerletzte Chunk (auch ein leerer) bekommt das Ende-Kennzeichen."""
        if self._pending is not None:
            if self._buf:
                self._seal(self._pending, False)
                self._pending = None
                self._seal(bytes(self._buf), True)
            else:
                self._seal(self._pending, True)
                self._pending = None
        else:
            self._seal(bytes(self._buf), True)
        self._buf.clear()


class _DecryptingReader(io.RawIOBase):
    """Liest verschluesselte Chunks und liefert den Klartext als Datenstrom; prueft Tag und Ende-Kennzeichen."""

    def __init__(self, src, aead: AESGCM, nonce_prefix: bytes, aad_base: bytes):
        self._src, self._aead, self._prefix, self._aad = src, aead, nonce_prefix, aad_base
        self._buf = b""
        self._counter = 0
        self._done = False
        self._first = True

    def readable(self) -> bool:
        return True

    def _next_chunk(self) -> None:
        raw_len = self._src.read(4)
        if len(raw_len) != 4:
            raise ArchiveError("Das Archiv ist unvollstaendig (abgeschnitten).")
        (length,) = struct.unpack(">I", raw_len)
        if length < 16 or length > MAX_CHUNK:
            raise ArchiveError("Das Archiv ist beschaedigt (ungueltige Chunk-Laenge).")
        ct = self._src.read(length)
        if len(ct) != length:
            raise ArchiveError("Das Archiv ist unvollstaendig (abgeschnitten).")
        nonce = _chunk_nonce(self._prefix, self._counter)
        peek = self._src.read(1)
        final = peek == b""
        if peek:
            self._src.seek(-1, os.SEEK_CUR)
        try:
            plain = self._aead.decrypt(nonce, ct, self._aad + (b"\x01" if final else b"\x00"))
        except InvalidTag:
            if self._first:
                raise ArchiveError("Passwort falsch oder Archiv beschaedigt.") from None
            raise ArchiveError("Das Archiv ist beschaedigt oder unvollstaendig.") from None
        self._first = False
        self._counter += 1
        self._buf += plain
        if final:
            self._done = True

    def readinto(self, b) -> int:
        while not self._buf and not self._done:
            self._next_chunk()
        n = min(len(b), len(self._buf))
        b[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n


def _header(salt: bytes, nonce_prefix: bytes) -> bytes:
    return json.dumps({
        "format": FORMAT,
        "kdf": {"name": "scrypt", "salt": base64.b64encode(salt).decode(), "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P},
        "chunk_size": CHUNK_SIZE,
        "nonce_prefix": base64.b64encode(nonce_prefix).decode(),
    }, separators=(",", ":")).encode("utf-8")


def snapshot_database(db_path: Path, key: bytes, target: Path) -> int:
    """Konsistenter Stand der (womoeglich laufenden) Datenbank per VACUUM INTO; bleibt mit demselben Schluessel verschluesselt."""
    from .crypto import open_database

    target = Path(target)
    if target.exists():
        target.unlink()
    con = open_database(Path(db_path), key, read_only=True, create=False)
    try:
        # query_only sperrt auch VACUUM INTO; die Quelle bleibt durch mode=ro der Verbindung geschuetzt,
        # geschrieben wird nur die neue Zieldatei.
        con.execute("PRAGMA query_only = 0")
        con.execute("VACUUM INTO ?", (str(target),))
    finally:
        con.close()
    return target.stat().st_size


def _tar_add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = int(datetime.now().timestamp())
    info.mode = 0o600
    tar.addfile(info, io.BytesIO(data))


def _check_free_space(db_path: Path, target_dir: Path, work_dir: Path) -> None:
    """Bricht frueh und mit klarer Meldung ab, wenn der Platz fuer Zwischenkopie und Archiv nicht reicht."""
    import shutil

    size = sum(p.stat().st_size for p in (db_path, db_path.with_name(db_path.name + "-wal")) if p.exists())
    need = int(size * 1.05) + 64 * 1024 * 1024
    try:
        same = os.stat(target_dir).st_dev == os.stat(work_dir).st_dev
    except OSError:
        same = True
    checks = [(target_dir, need * 2 if same else need)] + ([] if same else [(work_dir, need)])
    for folder, required in checks:
        free = shutil.disk_usage(folder).free
        if free < required:
            raise ArchiveError(f"Auf dem Laufwerk von {folder} ist zu wenig Platz: frei {free / 1e9:.1f} GB, "
                               f"gebraucht {required / 1e9:.1f} GB (Zwischenkopie und Archiv).")


def create_archive(*, db_path: Path, key: bytes, config_path: Path | None, target: Path, password: str,
                   schema_version: int | str = "", progress: Progress | None = None, work_dir: Path | None = None) -> Path:
    """Schreibt das Umzugsarchiv nach `target`. Der Zwischenstand der Datenbank liegt in `work_dir`
    (Standard: neben dem Ziel, braucht dort so viel Platz wie die Datenbank) und wird danach geloescht."""
    if len(password) < MIN_PASSWORD:
        raise ArchiveError(f"Das Passwort muss mindestens {MIN_PASSWORD} Zeichen lang sein.")
    if len(key) != 32:
        raise ArchiveError("Der Datenbankschluessel muss 32 Byte lang sein.")
    target = Path(target)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ArchiveError(f"Der Zielordner {target.parent} ist nicht erreichbar oder nicht beschreibbar ({e.strerror or e}).") from e
    work = Path(work_dir) if work_dir else target.parent
    say = progress or (lambda *_: None)

    _check_free_space(Path(db_path), target.parent, work)

    snap_fd, snap_name = tempfile.mkstemp(prefix="zeitspur-snapshot-", suffix=".db", dir=work)
    os.close(snap_fd)
    snap = Path(snap_name)
    tmp = target.with_name(target.name + ".tmp")
    try:
        say("Datenbank sichern", 0, 0)
        db_bytes = snapshot_database(db_path, key, snap)
        manifest = {
            "format": FORMAT, "app_version": __version__, "schema_version": str(schema_version),
            "created": datetime.now().astimezone().isoformat(timespec="seconds"), "source_platform": "windows" if sys.platform == "win32" else sys.platform,
            "db_bytes": db_bytes, "db_file": DB_NAME, "key_file": KEY_NAME,
            "config_file": CONFIG_NAME if config_path and Path(config_path).exists() else None,
            "not_included": NOT_INCLUDED,
        }
        salt, prefix = os.urandom(16), os.urandom(4)
        header = _header(salt, prefix)
        aad = MAGIC + struct.pack(">I", len(header)) + header
        aead = AESGCM(_derive(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P))
        with open(tmp, "wb") as out:
            out.write(aad)
            writer = _EncryptingWriter(out, aead, prefix, aad)
            with tarfile.open(fileobj=writer, mode="w|", format=tarfile.PAX_FORMAT) as tar:
                _tar_add_bytes(tar, MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8"))
                _tar_add_bytes(tar, KEY_NAME, key.hex().encode("ascii"))
                if manifest["config_file"]:
                    _tar_add_bytes(tar, CONFIG_NAME, Path(config_path).read_bytes())
                info = tarfile.TarInfo(DB_NAME)
                info.size, info.mode, info.mtime = db_bytes, 0o600, int(datetime.now().timestamp())
                with open(snap, "rb") as f:
                    done = 0

                    class _Counting:
                        def read(self, n: int = -1) -> bytes:
                            nonlocal done
                            data = f.read(n)
                            done += len(data)
                            say("Archiv schreiben", done, db_bytes)
                            return data

                    tar.addfile(info, _Counting())
            writer.finish()
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, target)
    finally:
        for p in (snap, tmp):
            try:
                p.unlink()
            except OSError:
                pass
    return target


def read_manifest_and_extract(archive: Path, password: str, dest: Path, progress: Progress | None = None) -> dict:
    """Entschluesselt `archive` und legt manifest.json, key.hex, zeitspur.db und config.yaml in `dest` ab.
    Gibt das Manifest zurueck. Wirft ArchiveError bei falschem Passwort, Beschaedigung oder Abschneiden.
    Es werden ausschliesslich die vier bekannten Dateinamen geschrieben (kein Pfad aus dem Archiv)."""
    say = progress or (lambda *_: None)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    allowed = {MANIFEST_NAME, KEY_NAME, DB_NAME, CONFIG_NAME}
    manifest: dict = {}
    with open(archive, "rb") as src:
        if src.read(len(MAGIC)) != MAGIC:
            raise ArchiveError("Das ist kein Zeitspur-Umzugsarchiv.")
        raw_len = src.read(4)
        if len(raw_len) != 4:
            raise ArchiveError("Das Archiv ist unvollstaendig.")
        (hlen,) = struct.unpack(">I", raw_len)
        if hlen > MAX_HEADER:
            raise ArchiveError("Das Archiv ist beschaedigt (Kopf zu gross).")
        header_raw = src.read(hlen)
        if len(header_raw) != hlen:
            raise ArchiveError("Das Archiv ist unvollstaendig.")
        try:
            head = json.loads(header_raw)
            kdf = head["kdf"]
            if head["format"] != FORMAT or kdf["name"] != "scrypt":
                raise ArchiveError("Unbekanntes Archivformat (neuere Zeitspur-Version noetig).")
            salt, prefix = base64.b64decode(kdf["salt"]), base64.b64decode(head["nonce_prefix"])
            n, r, p = int(kdf["n"]), int(kdf["r"]), int(kdf["p"])
        except (KeyError, ValueError, TypeError) as e:
            raise ArchiveError("Das Archiv ist beschaedigt (Kopf unlesbar).") from e
        if n > 2 ** 20 or r > 16 or p > 4 or len(prefix) != 4:
            raise ArchiveError("Das Archiv ist beschaedigt (unplausible Parameter).")
        aad = MAGIC + raw_len + header_raw
        aead = AESGCM(_derive(password, salt, n, r, p))
        reader = io.BufferedReader(_DecryptingReader(src, aead, prefix, aad), buffer_size=CHUNK_SIZE)
        with tarfile.open(fileobj=reader, mode="r|") as tar:
            for member in tar:
                if member.name not in allowed or not member.isreg():
                    continue
                out_path = dest / member.name
                f = tar.extractfile(member)
                with open(out_path, "wb") as out:
                    copied = 0
                    while True:
                        data = f.read(CHUNK_SIZE)
                        if not data:
                            break
                        out.write(data)
                        copied += len(data)
                        if member.name == DB_NAME:
                            say("Archiv auspacken", copied, member.size)
                if member.name == MANIFEST_NAME:
                    manifest = json.loads(out_path.read_text(encoding="utf-8"))
            # Den Strom bis zum Ende lesen, damit das Ende-Kennzeichen des letzten Chunks geprueft wird.
            while reader.read(CHUNK_SIZE):
                pass
    if not manifest or not (dest / KEY_NAME).exists() or not (dest / DB_NAME).exists():
        raise ArchiveError("Das Archiv ist unvollstaendig (Datenbank oder Schluessel fehlt).")
    return manifest


# --------------------------------------------------------------------------- Import

DB_SIDE_FILES = ("-wal", "-shm", "-journal")
KEY_FILE_NAME = "key.bin"
CONFIG_FROM_ARCHIVE = "config.aus-archiv.yaml"
PENDING_DIR = ".import-pending"      # vorbereiteter Import, wird beim naechsten Start eingespielt
PENDING_FILE = "pending.json"
NEW_KEY_NAME = "key.bin.new"         # der Schluessel, schon mit dem Schutz DIESES Rechners verpackt


def _remove_tree(path: Path) -> None:
    """Loescht den Zwischenordner, auch wenn einzelne Dateien klemmen."""
    import shutil

    shutil.rmtree(path, ignore_errors=True)


def _stage(archive: Path, password: str, work: Path, progress: Progress | None) -> dict:
    """Entpackt nach `work` und prueft alles, ohne den Datenordner anzufassen. Danach liegen in `work`
    manifest.json, zeitspur.db, key.bin.new (Schluessel schon neu verpackt) und evtl. config.yaml -
    der Klartext-Schluessel (key.hex) ist da bereits wieder geloescht."""
    from .crypto import KEY_BYTES, WrongKeyError, open_database, protect_key
    from .storage import SCHEMA_VERSION

    manifest = read_manifest_and_extract(archive, password, work, progress)
    try:
        schema = int(manifest.get("schema_version", 0))
    except (TypeError, ValueError):
        raise ArchiveError("Das Archiv hat keine gueltige Schema-Version.") from None
    if schema > SCHEMA_VERSION:
        raise ArchiveError(f"Das Archiv stammt aus einer neueren Zeitspur-Version (Schema {schema}, diese kennt "
                           f"{SCHEMA_VERSION}). Bitte zuerst Zeitspur aktualisieren.")
    key_file = work / KEY_NAME
    try:
        key = bytes.fromhex(key_file.read_text(encoding="ascii").strip())
    except ValueError:
        raise ArchiveError("Der Schluessel im Archiv ist unlesbar.") from None
    if len(key) != KEY_BYTES:
        raise ArchiveError("Der Schluessel im Archiv hat die falsche Laenge.")
    try:
        con = open_database(work / DB_NAME, key, read_only=True, create=False)
    except WrongKeyError as e:
        raise ArchiveError(f"Die Datenbank im Archiv ist mit dem Schluessel nicht lesbar: {e}") from e
    try:
        entries = con.execute("SELECT count(*) FROM entries").fetchone()[0]
    finally:
        con.close()
    # Schutz dieses Rechners schon jetzt: scheitert er (z. B. gesperrter Schluesselbund), bleibt alles wie es war.
    (work / NEW_KEY_NAME).write_bytes(protect_key(key))
    key_file.unlink()
    return dict(manifest, entries=entries)


def _apply(work: Path, data: Path, db_target: Path, *, replace: bool, use_config: bool, manifest: dict) -> dict:
    """Legt den vorbereiteten Stand aus `work` in den Datenordner. Vorhandenes wird nur beiseitegelegt, und
    scheitert etwas mittendrin, wird der alte Stand zurueckgeholt."""
    key_target = data / KEY_FILE_NAME
    if (db_target.exists() or key_target.exists()) and not replace:
        raise ArchiveError("Im Datenordner liegt schon eine Zeitspur-Datenbank. Zum Ersetzen ausdruecklich "
                           "bestaetigen - die vorhandene wird dann nur beiseitegelegt, nicht geloescht.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    moved: list[tuple[Path, Path]] = []     # (Original, Sicherung)
    backup = None
    try:
        candidates = [db_target, *(db_target.with_name(db_target.name + s) for s in DB_SIDE_FILES), key_target]
        if any(p.exists() for p in candidates[:1] + candidates[-1:]):
            backup = stamp
            for src in candidates:
                if src.exists():
                    dst = src.with_name(f"{src.name}.vor-import-{stamp}")
                    os.replace(src, dst)
                    moved.append((src, dst))
        db_target.parent.mkdir(parents=True, exist_ok=True)
        tmp_key = data / (KEY_FILE_NAME + ".tmp")
        tmp_key.write_bytes((work / NEW_KEY_NAME).read_bytes())
        os.replace(tmp_key, key_target)
        os.replace(work / DB_NAME, db_target)
        if sys.platform != "win32":
            os.chmod(db_target, 0o600)
    except OSError as e:
        for orig, saved in reversed(moved):          # alten Stand zurueckholen
            try:
                for p in (orig,):
                    if p.exists():
                        p.unlink()
                os.replace(saved, orig)
            except OSError:
                pass
        raise ArchiveError(f"Die Datenbank liess sich nicht einspielen - laeuft Zeitspur noch? ({e})") from e
    cfg_src = work / CONFIG_NAME
    if use_config and cfg_src.exists():
        cfg_target = data / CONFIG_NAME
        os.replace(cfg_src, cfg_target if not cfg_target.exists() else data / CONFIG_FROM_ARCHIVE)
    return dict(manifest, backup=backup)


def import_archive(archive: Path, password: str, data_dir: Path | None = None, *, replace: bool = False,
                   use_config: bool = True, db_path: Path | None = None, progress: Progress | None = None) -> dict:
    """Spielt ein Umzugsarchiv sofort in den Zeitspur-Datenordner ein (Windows und Mac gleichermassen).

    - Zeitspur muss beendet sein (aus der laufenden App heraus: stage_import, eingespielt wird beim naechsten Start).
      Ist im Datenordner schon eine Datenbank, bricht der Import ab, ausser mit `replace=True`: dann wandert die
      vorhandene Datenbank samt key.bin unter dem Namen `*.vor-import-<Zeitstempel>` beiseite - nichts wird geloescht.
    - Der Rohschluessel wird mit dem Schutz DIESES Rechners neu verpackt (DPAPI bzw. Schluesselbund).
    - Die Einstellungen aus dem Archiv werden uebernommen, wenn es noch keine config.yaml gibt (und `use_config`);
      sonst bleibt die vorhandene unberuehrt und die aus dem Archiv liegt als `config.aus-archiv.yaml` daneben.
    - Vor jeder Aenderung im Datenordner wird geprueft: Passwort/Archiv in Ordnung, Schema nicht neuer als diese
      Programmversion, Datenbank mit dem Schluessel lesbar. Bei einem Fehler bleibt der Datenordner unveraendert.
    - `db_path`: Ziel der Datenbank, falls sie nicht im Datenordner liegt (Einstellung db_path).
    Gibt das Manifest zurueck, ergaenzt um "entries" (Anzahl Eintraege) und "backup" (Zeitstempel oder None).
    """
    from . import config as _config

    data = Path(data_dir) if data_dir else _config.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    db_target = Path(db_path) if db_path else data / DB_NAME
    if (db_target.exists() or (data / KEY_FILE_NAME).exists()) and not replace:
        raise ArchiveError("Im Datenordner liegt schon eine Zeitspur-Datenbank. Zum Ersetzen ausdruecklich "
                           "bestaetigen - die vorhandene wird dann nur beiseitegelegt, nicht geloescht.")
    work = Path(tempfile.mkdtemp(prefix=".import-", dir=data))   # gleiches Laufwerk: Verschieben = Umbenennen
    try:
        manifest = _stage(archive, password, work, progress)
        return _apply(work, data, db_target, replace=replace, use_config=use_config, manifest=manifest)
    finally:
        _remove_tree(work)


def stage_import(archive: Path, password: str, data_dir: Path | None = None, *, db_path: Path | None = None,
                 use_config: bool = False, progress: Progress | None = None) -> dict:
    """Bereitet den Import aus der LAUFENDEN App vor: entpackt und prueft das Archiv und legt das Ergebnis in
    `<Datenordner>/.import-pending`. Eingespielt wird es von apply_pending_import() beim naechsten Start, bevor die
    Datenbank geoeffnet wird. Im Datenordner bleibt bis dahin alles unveraendert; der Klartext-Schluessel liegt nie
    auf der Platte (nur schon neu verpackt). Ein frueher vorbereiteter, nicht eingespielter Import wird ersetzt."""
    from . import config as _config

    data = Path(data_dir) if data_dir else _config.data_dir()
    pending = data / PENDING_DIR
    _remove_tree(pending)
    pending.mkdir(parents=True)
    try:
        manifest = _stage(archive, password, pending, progress)
        (pending / PENDING_FILE).write_text(json.dumps({
            "manifest": manifest, "use_config": bool(use_config),
            "db_path": str(db_path) if db_path else None,
            "created": datetime.now().astimezone().isoformat(timespec="seconds")}, ensure_ascii=False), encoding="utf-8")
    except BaseException:
        _remove_tree(pending)
        raise
    return manifest


def pending_import(data_dir: Path | None = None) -> dict | None:
    """Das Manifest eines vorbereiteten, noch nicht eingespielten Imports - oder None."""
    from . import config as _config

    f = (Path(data_dir) if data_dir else _config.data_dir()) / PENDING_DIR / PENDING_FILE
    try:
        return json.loads(f.read_text(encoding="utf-8"))["manifest"]
    except (OSError, ValueError, KeyError):
        return None


def apply_pending_import(data_dir: Path | None = None, *, db_path: Path | None = None) -> dict | None:
    """Spielt einen mit stage_import vorbereiteten Import ein. Beim Start AUFRUFEN, bevor die Datenbank offen ist.
    Gibt None zurueck, wenn nichts vorbereitet war; sonst das Manifest (mit "entries" und "backup").
    Die bisherige Datenbank und key.bin bleiben als `*.vor-import-<Zeitstempel>` erhalten."""
    from . import config as _config

    data = Path(data_dir) if data_dir else _config.data_dir()
    pending = data / PENDING_DIR
    if not pending.exists():
        return None
    try:
        meta = json.loads((pending / PENDING_FILE).read_text(encoding="utf-8"))
        manifest = meta["manifest"]
        if not (pending / DB_NAME).exists() or not (pending / NEW_KEY_NAME).exists():
            raise KeyError("Dateien fehlen")
    except (OSError, ValueError, KeyError):
        _remove_tree(pending)           # unvollstaendig vorbereitet: verwerfen, bestehende Daten bleiben
        raise ArchiveError("Der vorbereitete Import war unvollstaendig und wurde verworfen.") from None
    target = Path(db_path) if db_path else (Path(meta["db_path"]) if meta.get("db_path") else data / DB_NAME)
    try:
        return _apply(pending, data, target, replace=True, use_config=bool(meta.get("use_config")), manifest=manifest)
    finally:
        _remove_tree(pending)
