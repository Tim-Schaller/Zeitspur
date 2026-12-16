"""Datenordner und Protokolle am Mac (config.py)."""
import stat
import sys

import pytest

from zeitspur import config

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Mac-Pfade")


def test_datenordner_und_protokolle_unter_library(monkeypatch, tmp_path):
    monkeypatch.delenv("ZEITSPUR_DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config.data_dir() == tmp_path / "Library" / "Application Support" / "Zeitspur"
    assert config.logs_dir() == tmp_path / "Library" / "Logs" / "Zeitspur"
    assert config.key_path() == config.data_dir() / "key.bin"
    assert config.Config().resolved_db_path == config.data_dir() / "zeitspur.db"
    d = config.ensure_data_dir()
    assert d.is_dir() and config.logs_dir().is_dir()
    assert not (d / "logs").exists()
    assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_testordner_behaelt_protokolle_bei_sich(data_dir):
    """Mit ZEITSPUR_DATA_DIR (Tests, portable Nutzung) bleibt alles im Datenordner - auch die Protokolle."""
    assert config.data_dir() == data_dir
    assert config.logs_dir() == data_dir / "logs"
    config.ensure_data_dir()
    assert (data_dir / "logs").is_dir()


def test_eigener_db_pfad_mit_home_und_variablen(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ZS_ORT", str(tmp_path / "anders"))
    assert config.Config(db_path="~/Daten/zeitspur.db").resolved_db_path == tmp_path / "Daten" / "zeitspur.db"
    assert config.Config(db_path="$ZS_ORT/zeitspur.db").resolved_db_path == tmp_path / "anders" / "zeitspur.db"


def test_standardpfad_in_der_konfiguration_ist_ein_mac_pfad(data_dir):
    path = config.save_config(config.Config())
    text = path.read_text(encoding="utf-8")
    assert "~/Library/Application Support/Zeitspur/zeitspur.db" in text and "LOCALAPPDATA" not in text
    assert config.load_config().resolved_db_path == data_dir / "zeitspur.db"


def test_keine_klartext_tempdateien_bei_grossen_abfragen(storage):
    """Gegenstueck zu test_storage.test_no_plaintext_temp_files_during_heavy_queries: am Mac in $TMPDIR."""
    import glob
    import os
    import tempfile

    from tests.helpers import make_entry

    tmp = os.environ.get("TMPDIR") or tempfile.gettempdir()
    before = set(glob.glob(os.path.join(tmp, "etilqs_*")))
    t0 = 1_767_261_600_000
    for i in range(300):
        make_entry(storage, t0 + i * 1000, process_name=f"App{i % 7}", window_title=f"Fenster {i}",
                   ocr_text=" ".join(os.urandom(6).hex() for _ in range(80)))
    with storage._lock:
        storage._con.execute("PRAGMA cache_size = -64")
    storage.search("a", limit=500)
    storage._rows("SELECT window_title, group_concat(ocr_text) FROM entries GROUP BY window_title ORDER BY 2 DESC")
    assert set(glob.glob(os.path.join(tmp, "etilqs_*"))) - before == set()
