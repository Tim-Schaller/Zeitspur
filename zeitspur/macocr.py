"""Texterkennung am Mac mit Apple Vision (VNRecognizeTextRequest) statt tesseract.exe.

Gleiche Schnittstelle wie ocr.TesseractEngine (recognize/kill/available/missing_languages/version), gleiches
Ergebnis (ocr.OcrResult). Alles im Speicher: das PNG geht als NSData an Vision, es entsteht keine Bilddatei.
Vision rechnet auf der Neural Engine; gemessen am 16.12.2026 (Apple M6) braucht ein volles Retina-Bildschirmfoto
mit 76 Zeilen 0,14 s - im QoS "background" aber 0,64 s. Der OCR-Thread laeuft deshalb mit "utility"
(macutil.set_thread_low_priority). Der allererste Aufruf eines Prozesses laedt die Modelle und dauert laenger.

Die Sprachkorrektur kostet am meisten: gemessen am 17.12.2026 an einem textreichen 3440x1440-Bild 0,65 s CPU je
Bild mit und 0,16 s ohne, bei 82 % statt 77 % richtig erkannten Woertern. Im Akkubetrieb (falls die Texterkennung
dort ueberhaupt laeuft, siehe ocr_pause_on_battery) verzichtet Zeitspur deshalb darauf; am Netzteil nicht.
"""
from __future__ import annotations

import logging
import platform
import threading

from .ocr import OcrError, OcrResult

log = logging.getLogger(__name__)

# Tesseract-Sprachcodes (config.ocr_language, z. B. "deu+eng") -> Vision-Sprachen
LANGUAGES = {
    "deu": "de-DE", "eng": "en-US", "fra": "fr-FR", "ita": "it-IT", "spa": "es-ES", "por": "pt-BR",
    "nld": "nl-NL", "pol": "pl-PL", "swe": "sv-SE", "dan": "da-DK", "nor": "no-NO", "fin": "fi-FI",
    "ces": "cs-CZ", "ron": "ro-RO", "tur": "tr-TR", "ukr": "uk-UA", "rus": "ru-RU",
}
DEFAULT_LANGUAGES = ["de-DE", "en-US"]
# Ab dieser Luecke (in Zeilenhoehen) beginnt ein neuer Absatz - wie die Bloecke bei Tesseract
BLOCK_GAP_LINES = 1.2


def vision_languages(lang: str) -> list[str]:
    result = [LANGUAGES[code] for code in (lang or "").split("+") if code in LANGUAGES]
    return result or list(DEFAULT_LANGUAGES)


def assemble(lines: list[tuple[str, float, tuple[float, float, float, float]]], min_confidence: float) -> OcrResult:
    """Zeilen (Text, Konfidenz 0..1, Rahmen x/y/Breite/Hoehe normiert mit y nach oben) in Lesereihenfolge -> Text.

    Absaetze werden wie bei Tesseract durch Leerzeilen getrennt: bei grosser senkrechter Luecke oder wenn die
    naechste Zeile wieder weiter oben anfaengt (neue Spalte). Die Konfidenz ist der Mittelwert ueber die Woerter."""
    out: list[str] = []
    confs: list[float] = []
    words = 0
    prev = None
    for text, conf, (x, y, w, h) in lines:
        text = text.strip()
        if not text or conf * 100.0 < min_confidence:
            continue
        if prev is not None:
            px, py, pw, ph = prev
            gap = py - (y + h)                       # y zeigt nach oben: die naechste Zeile liegt darunter
            if gap > BLOCK_GAP_LINES * max(h, ph) or y > py + ph / 2:
                out.append("")
        out.append(text)
        n = len(text.split())
        words += n
        confs.extend([conf * 100.0] * n)
        prev = (x, y, w, h)
    return OcrResult(text="\n".join(out).strip(), confidence=(sum(confs) / len(confs)) if confs else None, words=words)


class VisionEngine:
    def __init__(self, *, lang: str = "deu+eng", psm: int = 3, min_confidence: float = 40.0, timeout: float = 120.0):
        self.lang = lang
        self.languages = vision_languages(lang)
        self.min_confidence = float(min_confidence)
        self.timeout = timeout          # Vision rechnet synchron; abgebrochen wird ueber kill()
        self._request = None
        self._lock = threading.Lock()
        self._stopping = False

    def available(self) -> bool:
        try:
            import Vision  # noqa: F401

            return True
        except Exception:
            return False

    def missing_languages(self) -> list[str]:
        """Sprachen aus ocr_language, die Vision nicht kennt (werden ignoriert)."""
        return [code for code in (self.lang or "").split("+") if code not in LANGUAGES]

    def version(self) -> str:
        return f"Apple Vision (macOS {platform.mac_ver()[0] or '?'})"

    def recognize(self, image_bytes: bytes) -> OcrResult:
        """OCR eines PNG/JPEG/WebP-Bildes (Bytes im Speicher)."""
        try:
            import objc
            import Vision
            from Foundation import NSData, NSDictionary
        except Exception as e:
            raise OcrError(f"Apple Vision nicht verfügbar: {e}") from e
        # Eigener Autorelease-Pool je Bild: Hintergrund-Threads haben keinen, sonst blieben die Objekte liegen
        with objc.autorelease_pool():
            request = Vision.VNRecognizeTextRequest.alloc().init()
            request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            request.setRecognitionLanguages_(self.languages)
            request.setUsesLanguageCorrection_(self._language_correction())
            with self._lock:
                if self._stopping:
                    raise OcrError("OCR wird beendet")
                self._request = request
            try:
                handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
                    NSData.dataWithBytes_length_(image_bytes, len(image_bytes)), NSDictionary.dictionary())
                ok, error = handler.performRequests_error_([request], None)
            except Exception as e:
                raise OcrError(f"Vision: {e}") from e
            finally:
                with self._lock:
                    self._request = None
            if not ok:
                raise OcrError(f"Vision: {error.localizedDescription() if error is not None else 'unbekannter Fehler'}")
            lines = []
            for obs in request.results() or []:
                candidates = obs.topCandidates_(1)
                if not candidates:
                    continue
                best = candidates[0]
                box = obs.boundingBox()
                lines.append((str(best.string()), float(best.confidence()),
                              (box.origin.x, box.origin.y, box.size.width, box.size.height)))
        return assemble(lines, self.min_confidence)

    @staticmethod
    def _language_correction() -> bool:
        from . import winutil

        try:
            return not winutil.on_battery()
        except Exception:
            return True

    def kill(self) -> None:
        """Bricht eine laufende Erkennung ab (beim Beenden)."""
        with self._lock:
            self._stopping = True
            request = self._request
        if request is not None:
            try:
                request.cancel()
            except Exception:
                pass
