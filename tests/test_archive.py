import struct

import pytest

from tests.helpers import make_entry
from zeitspur import archive
from zeitspur.crypto import open_database
from zeitspur.storage import SCHEMA_VERSION, ReadOnlyStorage

PW = "ein-gutes-passwort"


@pytest.fixture
def packed(storage, key, tmp_path):
    for i in range(5):
        make_entry(storage, 1_000_000 + i * 10_000, window_title=f"Fenster {i}", ocr_text=f"Text {i}")
    cfg = tmp_path / "config.yaml"
    cfg.write_text("interval_s: 5\n", encoding="utf-8")
    target = tmp_path / "out" / f"umzug{archive.SUFFIX}"
    archive.create_archive(db_path=storage.db_path, key=key, config_path=cfg, target=target, password=PW,
                           schema_version=SCHEMA_VERSION, work_dir=tmp_path)
    return target


def test_roundtrip_datenbank_mit_schluessel_lesbar(packed, key, tmp_path):
    dest = tmp_path / "neu"
    manifest = archive.read_manifest_and_extract(packed, PW, dest)
    assert manifest["schema_version"] == str(SCHEMA_VERSION)
    assert manifest["not_included"]
    assert bytes.fromhex((dest / archive.KEY_NAME).read_text()) == key
    assert (dest / archive.CONFIG_NAME).read_text(encoding="utf-8") == "interval_s: 5\n"
    r = ReadOnlyStorage(dest / archive.DB_NAME, bytes.fromhex((dest / archive.KEY_NAME).read_text()))
    try:
        assert r.stats()["entries"] == 5
    finally:
        r.close()


def test_archiv_enthaelt_keinen_klartext(packed, key):
    raw = packed.read_bytes()
    assert raw.startswith(archive.MAGIC)
    assert key.hex().encode() not in raw and b"SQLite format 3" not in raw and b"Fenster" not in raw


def test_falsches_passwort(packed, tmp_path):
    with pytest.raises(archive.ArchiveError, match="Passwort"):
        archive.read_manifest_and_extract(packed, PW + "x", tmp_path / "neu")


def test_abgeschnittenes_archiv_wird_erkannt(packed, tmp_path):
    data = packed.read_bytes()
    cut = tmp_path / "kurz.zeitspur-archiv"
    cut.write_bytes(data[:-40])
    with pytest.raises(archive.ArchiveError):
        archive.read_manifest_and_extract(cut, PW, tmp_path / "neu")


def test_manipuliertes_archiv_wird_erkannt(packed, tmp_path):
    data = bytearray(packed.read_bytes())
    data[-100] ^= 0x01
    bad = tmp_path / "bad.zeitspur-archiv"
    bad.write_bytes(bytes(data))
    with pytest.raises(archive.ArchiveError):
        archive.read_manifest_and_extract(bad, PW, tmp_path / "neu")


def test_fremde_datei(tmp_path):
    f = tmp_path / "x.zeitspur-archiv"
    f.write_bytes(b"kein archiv")
    with pytest.raises(archive.ArchiveError, match="kein Zeitspur"):
        archive.read_manifest_and_extract(f, PW, tmp_path / "neu")


def test_zu_kurzes_passwort(storage, key, tmp_path):
    with pytest.raises(archive.ArchiveError, match="mindestens"):
        archive.create_archive(db_path=storage.db_path, key=key, config_path=None, target=tmp_path / "a", password="kurz")


def test_grosse_datenbank_ueber_mehrere_chunks(storage, key, tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "CHUNK_SIZE", 4096)
    monkeypatch.setattr(archive, "MAX_CHUNK", 4096 + 1024)
    for i in range(30):
        make_entry(storage, 2_000_000 + i * 10_000, ocr_text="x" * 500)
    target = tmp_path / "g.zeitspur-archiv"
    archive.create_archive(db_path=storage.db_path, key=key, config_path=None, target=target, password=PW, work_dir=tmp_path)
    dest = tmp_path / "neu"
    manifest = archive.read_manifest_and_extract(target, PW, dest)
    assert manifest["config_file"] is None and not (dest / archive.CONFIG_NAME).exists()
    assert (dest / archive.DB_NAME).stat().st_size == manifest["db_bytes"] > 4096 * 3
    con = open_database(dest / archive.DB_NAME, bytes.fromhex((dest / archive.KEY_NAME).read_text()), read_only=True)
    assert con.execute("SELECT count(*) FROM entries").fetchone()[0] == 30
    con.close()


def test_zwischenkopie_und_tmp_werden_aufgeraeumt(packed, tmp_path):
    assert not list(tmp_path.glob("zeitspur-snapshot-*"))
    assert not list(packed.parent.glob("*.tmp"))


# --------------------------------------------------------------------------- Import

from zeitspur import crypto  # noqa: E402


@pytest.fixture
def fresh(tmp_path):
    return tmp_path / "neuer-rechner"


def _entries(data):
    key = crypto.unprotect_key((data / "key.bin").read_bytes())
    r = ReadOnlyStorage(data / "zeitspur.db", key)
    try:
        return r.stats()["entries"]
    finally:
        r.close()


def test_import_in_frischen_ordner(packed, fresh):
    m = archive.import_archive(packed, PW, fresh)
    assert m["entries"] == 5 and m["backup"] is None
    assert _entries(fresh) == 5
    assert (fresh / "config.yaml").read_text(encoding="utf-8") == "interval_s: 5\n"
    assert not [p for p in fresh.iterdir() if p.name.startswith(".import-")]   # Klartext-Schluessel weg


def test_import_verweigert_vorhandene_datenbank(packed, fresh):
    archive.import_archive(packed, PW, fresh)
    before = (fresh / "zeitspur.db").read_bytes()
    with pytest.raises(archive.ArchiveError, match="schon eine"):
        archive.import_archive(packed, PW, fresh)
    assert (fresh / "zeitspur.db").read_bytes() == before


def test_import_replace_legt_vorhandene_beiseite(packed, fresh):
    archive.import_archive(packed, PW, fresh)
    old_key = (fresh / "key.bin").read_bytes()
    m = archive.import_archive(packed, PW, fresh, replace=True)
    assert m["backup"]
    assert (fresh / f"zeitspur.db.vor-import-{m['backup']}").exists()
    assert (fresh / f"key.bin.vor-import-{m['backup']}").read_bytes() == old_key
    assert _entries(fresh) == 5


def test_import_falsches_passwort_laesst_ordner_unveraendert(packed, fresh):
    with pytest.raises(archive.ArchiveError, match="Passwort"):
        archive.import_archive(packed, PW + "x", fresh)
    assert not list(fresh.iterdir())


def test_import_vorhandene_config_bleibt(packed, fresh):
    fresh.mkdir()
    (fresh / "config.yaml").write_text("interval_s: 9\n", encoding="utf-8")
    archive.import_archive(packed, PW, fresh)
    assert (fresh / "config.yaml").read_text(encoding="utf-8") == "interval_s: 9\n"
    assert (fresh / archive.CONFIG_FROM_ARCHIVE).read_text(encoding="utf-8") == "interval_s: 5\n"


def test_import_ohne_einstellungen(packed, fresh):
    archive.import_archive(packed, PW, fresh, use_config=False)
    assert not (fresh / "config.yaml").exists() and not (fresh / archive.CONFIG_FROM_ARCHIVE).exists()


def test_import_neueres_schema_wird_abgelehnt(storage, key, tmp_path, fresh):
    target = tmp_path / "neu.zeitspur-archiv"
    archive.create_archive(db_path=storage.db_path, key=key, config_path=None, target=target, password=PW,
                           schema_version=SCHEMA_VERSION + 1, work_dir=tmp_path)
    with pytest.raises(archive.ArchiveError, match="neueren"):
        archive.import_archive(target, PW, fresh)
    assert not (fresh / "zeitspur.db").exists()


# --------------------------------------------------------------------------- vorbereiteter Import (laufende App)

def test_stage_import_aendert_datenordner_nicht_und_laesst_keinen_klartext_schluessel(packed, fresh):
    fresh.mkdir()
    (fresh / "zeitspur.db").write_bytes(b"alte datenbank")
    m = archive.stage_import(packed, PW, fresh)
    assert m["entries"] == 5
    assert (fresh / "zeitspur.db").read_bytes() == b"alte datenbank"
    pend = fresh / archive.PENDING_DIR
    assert not (pend / archive.KEY_NAME).exists()                     # kein key.hex im Klartext
    assert key_hex_nirgends(pend)
    assert archive.pending_import(fresh)["entries"] == 5


def key_hex_nirgends(folder):
    """Der Schluessel darf nur verpackt (key.bin.new) vorliegen, nirgends als Hex-Text."""
    for f in folder.iterdir():
        if f.name == "zeitspur.db":
            continue
        data = f.read_bytes()
        if len(data) == 64 and all(c in b"0123456789abcdef" for c in data):
            return False
    return True


def test_apply_pending_spielt_ein_und_sichert_vorhandenes(packed, fresh):
    fresh.mkdir()
    (fresh / "zeitspur.db").write_bytes(b"alte datenbank")
    (fresh / "key.bin").write_bytes(b"alter schluessel")
    archive.stage_import(packed, PW, fresh)
    m = archive.apply_pending_import(fresh)
    assert m["entries"] == 5 and m["backup"]
    assert (fresh / f"zeitspur.db.vor-import-{m['backup']}").read_bytes() == b"alte datenbank"
    assert (fresh / f"key.bin.vor-import-{m['backup']}").read_bytes() == b"alter schluessel"
    assert _entries(fresh) == 5
    assert not (fresh / archive.PENDING_DIR).exists()
    assert archive.pending_import(fresh) is None
    assert archive.apply_pending_import(fresh) is None                # zweites Mal: nichts zu tun


def test_apply_pending_ohne_vorbereitung(fresh):
    fresh.mkdir()
    assert archive.apply_pending_import(fresh) is None


def test_apply_pending_unvollstaendig_wird_verworfen(packed, fresh):
    archive.stage_import(packed, PW, fresh)
    (fresh / archive.PENDING_DIR / archive.DB_NAME).unlink()
    with pytest.raises(archive.ArchiveError, match="unvollstaendig"):
        archive.apply_pending_import(fresh)
    assert not (fresh / archive.PENDING_DIR).exists()


def test_stage_import_falsches_passwort_hinterlaesst_nichts(packed, fresh):
    fresh.mkdir()
    with pytest.raises(archive.ArchiveError):
        archive.stage_import(packed, "falsch-falsch", fresh)
    assert not (fresh / archive.PENDING_DIR).exists()


def test_import_scheitert_mittendrin_alter_stand_kommt_zurueck(packed, fresh, monkeypatch):
    archive.import_archive(packed, PW, fresh)
    old_db, old_key = (fresh / "zeitspur.db").read_bytes(), (fresh / "key.bin").read_bytes()
    real = archive.os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        if str(dst).endswith("zeitspur.db") and ".vor-import-" not in str(dst) and not calls["n"]:
            calls["n"] += 1          # nur der erste Versuch scheitert; das Zurueckholen danach klappt
            raise OSError("gesperrt")
        return real(src, dst)

    monkeypatch.setattr(archive.os, "replace", flaky)
    with pytest.raises(archive.ArchiveError, match="Zeitspur noch"):
        archive.import_archive(packed, PW, fresh, replace=True)
    monkeypatch.undo()
    assert (fresh / "zeitspur.db").read_bytes() == old_db
    assert (fresh / "key.bin").read_bytes() == old_key


def test_zu_wenig_platz_wird_vorher_gemeldet(storage, key, tmp_path, monkeypatch):
    import shutil
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10, 10, 1000))
    with pytest.raises(archive.ArchiveError, match="zu wenig Platz"):
        archive.create_archive(db_path=storage.db_path, key=key, config_path=None, target=tmp_path / "x.zeitspur-archiv",
                               password=PW, work_dir=tmp_path)
    assert not list(tmp_path.glob("zeitspur-snapshot-*"))


def test_nicht_erreichbares_ziel_ist_eine_meldung_kein_traceback(storage, key, tmp_path):
    blocker = tmp_path / "datei"
    blocker.write_text("x")                       # unter einer Datei laesst sich kein Ordner anlegen
    with pytest.raises(archive.ArchiveError, match="nicht erreichbar"):
        archive.create_archive(db_path=storage.db_path, key=key, config_path=None,
                               target=blocker / "unter" / "a.zeitspur-archiv", password=PW)
