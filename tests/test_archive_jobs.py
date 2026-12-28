import threading

import pytest

from tests.helpers import make_entry
from zeitspur import archive
from zeitspur.app import App
from zeitspur.archive_jobs import ArchiveJobs
from zeitspur.config import Config

PW = "ein-gutes-passwort"


def _wait(jobs):
    jobs.join(30)
    return jobs.status()


def test_job_laeuft_und_liefert_ergebnis():
    jobs = ArchiveJobs()
    gate = threading.Event()

    def work(progress):
        progress("Schritt", 5, 10)
        gate.wait(5)
        return {"message": "fertig", "x": 1}

    jobs.start("export", work)
    assert jobs.busy() and jobs.status()["kind"] == "export"
    with pytest.raises(archive.ArchiveError, match="schon eine"):
        jobs.start("import", work)
    gate.set()
    st = _wait(jobs)
    assert st["state"] == "done" and st["message"] == "fertig" and st["result"]["x"] == 1
    assert (st["stage"], st["done"], st["total"]) == ("Schritt", 5, 10)


def test_job_fehler_wird_zur_meldung():
    jobs = ArchiveJobs()
    jobs.start("import", lambda p: (_ for _ in ()).throw(archive.ArchiveError("Passwort falsch")))
    st = _wait(jobs)
    assert st["state"] == "error" and st["message"] == "Passwort falsch"


def test_job_unerwarteter_fehler_zeigt_kein_innenleben():
    jobs = ArchiveJobs()
    jobs.start("export", lambda p: 1 / 0)
    st = _wait(jobs)
    assert st["state"] == "error" and "division" not in st["message"]


def test_neue_aufgabe_nach_ende_moeglich():
    jobs = ArchiveJobs()
    jobs.start("export", lambda p: {"message": "a"})
    _wait(jobs)
    jobs.start("export", lambda p: {"message": "b"})
    assert _wait(jobs)["message"] == "b"


# --------------------------------------------------------------------------- App-Ebene

@pytest.fixture
def app(storage, key, tmp_path):
    for i in range(4):
        make_entry(storage, 1_000_000 + i * 10_000, ocr_text=f"Text {i}")
    a = App(Config(db_path=str(storage.db_path)), storage.db_path.parent, first_run=False)
    a.storage, a.key = storage, key
    return a


def test_app_export_dann_import_vorbereiten_und_einspielen(app, tmp_path):
    target = tmp_path / "umzug"
    app.start_archive_export(str(target), PW)
    st = _wait(app.archive_jobs)
    assert st["state"] == "done", st
    assert (tmp_path / f"umzug{archive.SUFFIX}").exists()          # Endung ergaenzt

    app.start_archive_import(str(tmp_path / f"umzug{archive.SUFFIX}"), PW)
    st = _wait(app.archive_jobs)
    assert st["state"] == "done" and st["result"]["restart_ready"] and st["result"]["entries"] == 4
    assert app.archive_status()["pending_import"]["entries"] == 4

    app.storage.close()                                           # wie beim Neustart: Datenbank ist zu
    app._apply_pending_import()
    assert archive.pending_import(app.data_dir) is None
    assert list(app.data_dir.glob("zeitspur.db.vor-import-*"))


def test_app_export_verweigert_vorhandene_datei_und_kurzes_passwort(app, tmp_path):
    (tmp_path / "da.zeitspur-archiv").write_bytes(b"x")
    with pytest.raises(archive.ArchiveError, match="existiert schon"):
        app.start_archive_export(str(tmp_path / "da.zeitspur-archiv"), PW)
    app.start_archive_export(str(tmp_path / "neu.zeitspur-archiv"), "kurz")
    st = _wait(app.archive_jobs)
    assert st["state"] == "error" and "mindestens" in st["message"]


def test_app_import_falsches_passwort_und_fehlende_datei(app, tmp_path):
    with pytest.raises(archive.ArchiveError, match="nicht gefunden"):
        app.start_archive_import(str(tmp_path / "gibt-es-nicht"), PW)
    app.start_archive_export(str(tmp_path / "a.zeitspur-archiv"), PW)
    _wait(app.archive_jobs)
    app.start_archive_import(str(tmp_path / "a.zeitspur-archiv"), "ganz-falsch")
    st = _wait(app.archive_jobs)
    assert st["state"] == "error" and "Passwort" in st["message"]
    assert archive.pending_import(app.data_dir) is None


def test_app_restore_nur_in_der_ersteinrichtung(app, tmp_path):
    app.start_archive_export(str(tmp_path / "a.zeitspur-archiv"), PW)
    _wait(app.archive_jobs)
    with pytest.raises(archive.ArchiveError, match="schon eingerichtet"):
        app.start_archive_restore(str(tmp_path / "a.zeitspur-archiv"), PW)


def test_restart_for_import_nur_mit_vorbereitetem_archiv(app, tmp_path):
    assert app.restart_for_import() is False and not app.relaunch


def test_bridge_meldet_archivfehler_als_ergebnis(app, tmp_path):
    res = app.bridge.start_archive_import(str(tmp_path / "gibt-es-nicht"), PW)
    assert res["ok"] is False and "nicht gefunden" in res["message"]
    app.bridge.start_archive_export(str(tmp_path / "b.zeitspur-archiv"), PW)
    app.archive_jobs.join(30)
    st = app.bridge.archive_status()
    assert st["state"] == "done" and "pending_import" in st


def test_service_main_kennt_after_pid():
    from zeitspur import service_main

    assert service_main.parse_args(["--show", "--after-pid", "123"]).after_pid == 123
    assert service_main.parse_args([]).after_pid == 0
