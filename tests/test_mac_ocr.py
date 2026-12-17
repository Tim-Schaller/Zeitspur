"""Texterkennung am Mac (macocr.VisionEngine): Ergebnis im Format von OcrResult, Absaetze, Sprachen, Abbruch."""
import io
import os
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from zeitspur import macocr
from zeitspur.ocr import OcrError, OcrResult

needs_vision = pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision nur am Mac")


def _font(size=30):
    for f in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size)


def _png(lines, size=(1600, 900)):
    img = Image.new("L", size, 250)
    d = ImageDraw.Draw(img)
    for (x, y), text in lines:
        d.text((x, y), text, fill=15, font=_font())
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def test_sprachen_werden_uebersetzt():
    assert macocr.vision_languages("deu+eng") == ["de-DE", "en-US"]
    assert macocr.vision_languages("eng") == ["en-US"]
    assert macocr.vision_languages("xyz") == ["de-DE", "en-US"]           # unbekannt -> Vorgabe
    assert macocr.VisionEngine(lang="deu+xyz").missing_languages() == ["xyz"]


def test_zeilen_werden_zu_absaetzen():
    lines = [
        ("Besprechung um 10:00 Uhr", 1.0, (0.02, 0.90, 0.4, 0.03)),
        ("mit der Beispiel GmbH", 0.5, (0.02, 0.86, 0.3, 0.03)),          # direkt darunter: gleicher Absatz
        ("Zweiter Block weiter unten", 1.0, (0.02, 0.60, 0.4, 0.03)),     # grosse Luecke: neuer Absatz
        ("Seitenleiste", 1.0, (0.70, 0.92, 0.2, 0.03)),                   # wieder oben: neue Spalte
        ("unsicher", 0.3, (0.70, 0.88, 0.2, 0.03)),                       # unter der Mindestkonfidenz
    ]
    result = macocr.assemble(lines, 40.0)
    assert isinstance(result, OcrResult)
    assert result.text == ("Besprechung um 10:00 Uhr\nmit der Beispiel GmbH\n\nZweiter Block weiter unten\n\n"
                           "Seitenleiste")
    assert result.words == 4 + 4 + 4 + 1
    assert result.confidence == pytest.approx((4 * 100 + 4 * 50 + 4 * 100 + 100) / 13)


def test_leeres_ergebnis():
    assert macocr.assemble([], 40.0) == OcrResult(text="", confidence=None, words=0)


@needs_vision
def test_vision_erkennt_text_ohne_bilddateien():
    png = _png([((40, 40), "Besprechung mit der Beispiel GmbH um 10:00 Uhr"),
                ((40, 90), "Rechnung Nr. 4711 für Max Mustermann"),
                ((40, 400), "Second block with weekly report")])
    tmp = tempfile.gettempdir()
    before = set(os.listdir(tmp))
    engine = macocr.VisionEngine(lang="deu+eng", min_confidence=40)
    assert engine.available() and engine.version().startswith("Apple Vision")
    result = engine.recognize(png)
    assert "Beispiel GmbH" in result.text and "Mustermann" in result.text and "weekly report" in result.text
    assert "\n\n" in result.text                                          # zwei Absaetze
    assert result.words >= 15 and result.confidence and result.confidence > 40
    assert set(os.listdir(tmp)) - before == set()


@needs_vision
def test_vision_meldet_kaputte_bilder_als_ocr_fehler():
    with pytest.raises(OcrError):
        macocr.VisionEngine().recognize(b"kein Bild")


@needs_vision
def test_vision_nach_kill_nimmt_keine_auftraege_mehr_an():
    engine = macocr.VisionEngine()
    engine.kill()
    with pytest.raises(OcrError, match="beendet"):
        engine.recognize(_png([((10, 10), "Hallo")]))


@needs_vision
def test_vision_laeuft_im_ocr_thread_mit_utility_qos(storage, monkeypatch):
    """Der OCR-Worker setzt QoS "utility" (nicht "background") und speichert das Vision-Ergebnis."""
    import queue

    from zeitspur import winutil
    from zeitspur.ocr_worker import OcrWorker
    from tests.helpers import make_entry

    seen = queue.Queue()
    real = winutil.set_thread_low_priority
    monkeypatch.setattr(winutil, "set_thread_low_priority", lambda: (seen.put(threading.current_thread().name), real()))
    entry_id = make_entry(storage, 1_767_261_600_000)
    stop = threading.Event()
    worker = OcrWorker(macocr.VisionEngine(), storage, stop, backlog_enabled=False)
    worker.start()
    try:
        assert worker.submit(entry_id, _png([((40, 40), "Projektplan Beispiel GmbH")]))
        assert seen.get(timeout=5) == "ocr"
        for _ in range(300):
            if worker.processed:
                break
            stop.wait(0.1)
    finally:
        stop.set()
        worker.join(5)
    assert worker.processed == 1
    assert "Beispiel GmbH" in (storage.get_entry(entry_id)["ocr_text"] or "")


def test_sprachkorrektur_nur_am_netzteil(monkeypatch):
    from zeitspur import winutil

    monkeypatch.setattr(winutil, "on_battery", lambda: False)
    assert macocr.VisionEngine._language_correction() is True
    monkeypatch.setattr(winutil, "on_battery", lambda: True)
    assert macocr.VisionEngine._language_correction() is False
