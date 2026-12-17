"""Bildschirmfotos am Mac ueber ScreenCaptureKit (statt mss) - sparsam im Energieverbrauch.

mss nutzt am Mac CGWindowListCreateImage: Apple hat das abgekuendigt, es liefert nur Punkt- statt Pixelaufloesung
und ohne Bildschirmaufnahme-Freigabe still ein Bild mit nichts als dem Hintergrund. ScreenCaptureKit liefert jede
gewuenschte Groesse direkt aus der Grafikeinheit und kann ausgeschlossene Fenster gar nicht erst aufnehmen: Sie
fehlen im Bild, noch bevor capture.py die Stelle schwaerzt.

Energie: Die Aufnahme fragt meist nur ein Vorschaubild in Vergleichsgroesse an (160 px breit, skaliert die
Grafikeinheit) - Vollbilder nur, wenn sich etwas geaendert hat (capture.CaptureLoop._capture_two_stage). Die Liste
der Bildschirme und Fenster (SCShareableContent) wird nur neu gelesen, wenn sich die Monitore aendern oder ein
neues ausgeschlossenes Fenster auftaucht.

Ohne Freigabe wird nie aufgenommen (ScreenCapturePermissionError) - kein leeres Bild landet in der Datenbank.
"""
from __future__ import annotations

import logging
import threading

from PIL import Image

log = logging.getLogger(__name__)

TIMEOUT_S = 10.0

PERMISSION_MESSAGE = ("Zeitspur braucht noch die Freigabe für Bildschirmaufnahmen: in den Systemeinstellungen unter "
                      "„Datenschutz & Sicherheit → Bildschirm- & Systemaudioaufnahme“ Zeitspur einschalten. macOS "
                      "startet Zeitspur danach neu.")


class ScreenCapturePermissionError(RuntimeError):
    """Die Freigabe "Bildschirm- und Systemaudioaufnahme" fehlt."""

    def __init__(self, message: str = PERMISSION_MESSAGE):
        super().__init__(message)


def _wait(start) -> tuple:
    """Ruft eine ScreenCaptureKit-Funktion mit Abschluss-Block auf und wartet auf das Ergebnis."""
    done = threading.Event()
    box: list = []

    def handler(*args):
        box.append(args)
        done.set()

    start(handler)
    if not done.wait(TIMEOUT_S):
        raise RuntimeError("ScreenCaptureKit antwortet nicht")
    return box[0]


def _shareable_content():
    import ScreenCaptureKit as SCK

    content, error = _wait(lambda h: SCK.SCShareableContent
                           .getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(False, True, h))
    if error is not None or content is None:
        raise RuntimeError(f"Bildschirme nicht lesbar: {error.localizedDescription() if error else 'unbekannt'}")
    return content


class _ContentCache:
    """SCDisplay-/SCWindow-Objekte, bis sich Monitore oder die auszuschliessenden Fenster aendern."""

    def __init__(self):
        self.layout: tuple | None = None
        self.displays: dict[int, object] = {}
        self.windows: dict[int, object] = {}

    def get(self, layout: tuple, exclude_ids) -> "_ContentCache":
        if self.layout != layout or any(i not in self.windows for i in exclude_ids):
            content = _shareable_content()
            self.displays = {int(d.displayID()): d for d in content.displays()}
            self.windows = {int(w.windowID()): w for w in content.windows()}
            self.layout = layout
        return self

    def reset(self) -> None:
        self.layout = None


_cache = _ContentCache()


# Bitmap-Kennungen (CGImage.h)
_ALPHA_MASK = 0x1F
_ALPHA_PREMULTIPLIED_LAST, _ALPHA_PREMULTIPLIED_FIRST = 1, 2
_ALPHA_LAST, _ALPHA_FIRST, _ALPHA_NONE_SKIP_LAST, _ALPHA_NONE_SKIP_FIRST = 3, 4, 5, 6
_BYTE_ORDER_MASK = 0x7000
_BYTE_ORDER_32_LITTLE = 2 << 12


def _raw_mode(bitmap_info: int, bits_per_pixel: int) -> str | None:
    """PIL-Rohformat fuer die Bytes eines CGImage, oder None, wenn das Bild erst umgezeichnet werden muss."""
    if bits_per_pixel != 32:
        return None
    alpha = bitmap_info & _ALPHA_MASK
    little = (bitmap_info & _BYTE_ORDER_MASK) == _BYTE_ORDER_32_LITTLE
    first = alpha in (_ALPHA_PREMULTIPLIED_FIRST, _ALPHA_FIRST, _ALPHA_NONE_SKIP_FIRST)
    last = alpha in (_ALPHA_PREMULTIPLIED_LAST, _ALPHA_LAST, _ALPHA_NONE_SKIP_LAST)
    if little and first:
        return "BGRX"      # Speicher: B G R A
    if not little and last:
        return "RGBX"      # Speicher: R G B A
    if not little and first:
        return "XRGB"
    return None


def cgimage_to_pil(cgimage) -> Image.Image:
    """CGImage -> PIL RGB, ohne Umweg ueber Bilddateien."""
    import Quartz

    width, height = Quartz.CGImageGetWidth(cgimage), Quartz.CGImageGetHeight(cgimage)
    mode = _raw_mode(Quartz.CGImageGetBitmapInfo(cgimage), Quartz.CGImageGetBitsPerPixel(cgimage))
    if mode is None:
        cgimage = _redraw_bgrx(cgimage, width, height)
        mode = "BGRX"
    stride = Quartz.CGImageGetBytesPerRow(cgimage)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cgimage))
    return Image.frombytes("RGB", (width, height), bytes(data), "raw", mode, stride, 1)


def _redraw_bgrx(cgimage, width: int, height: int):
    import Quartz

    space = Quartz.CGColorSpaceCreateDeviceRGB()
    ctx = Quartz.CGBitmapContextCreate(None, width, height, 8, width * 4, space,
                                       _ALPHA_NONE_SKIP_FIRST | _BYTE_ORDER_32_LITTLE)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, width, height), cgimage)
    return Quartz.CGBitmapContextCreateImage(ctx)


def output_size(mon: dict, width: int | None, max_width: int) -> tuple[int, int]:
    """Bildgroesse in Pixeln. `width` gesetzt: genau so breit (Vorschaubild fuer den Vergleich). Sonst so viel,
    wie Speichern und Texterkennung brauchen: mindestens ein Pixel je Punkt (so scharf wie ein Bildschirm ohne
    Retina), hoechstens die echte Pixelzahl, und nicht mehr als max_width, wenn das schon reicht. Ein Retina-Bild in
    voller Aufloesung waere 2,5-mal so gross und muesste fuer die Datenbank ohnehin verkleinert werden."""
    pw, ph = mon["width"], mon["height"]
    native = mon.get("pixel_width") or pw
    if width is None:
        width = min(native, max(max_width, pw))
    width = max(1, int(width))
    return width, max(1, round(ph * width / max(1, pw)))


def _screenshot(display, excluded_windows: list, size: tuple[int, int], *, thumbnail: bool):
    import ScreenCaptureKit as SCK

    flt = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, excluded_windows)
    cfg = SCK.SCStreamConfiguration.alloc().init()
    cfg.setWidth_(size[0])
    cfg.setHeight_(size[1])
    cfg.setShowsCursor_(False)
    if thumbnail and hasattr(SCK, "SCCaptureResolutionNominal"):
        cfg.setCaptureResolution_(SCK.SCCaptureResolutionNominal)   # Vorschaubild: nicht erst in Retina rendern
    image, error = _wait(lambda h: SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
        flt, cfg, h))
    if error is not None or image is None:
        raise RuntimeError(f"Bildschirmfoto fehlgeschlagen: {error.localizedDescription() if error else 'leer'}")
    return image


def grab_all(monitors: list[dict], exclude_ids=frozenset(), *, width: int | None = None,
             max_width: int = 1920) -> list[tuple[int, dict, Image.Image]]:
    """Ein Bildschirmfoto je Monitor (Eintraege aus macutil.monitors(), mit "monitor_id" oder in der Reihenfolge
    1, 2 ...). `exclude_ids`: Fensternummern, die ScreenCaptureKit gar nicht erst aufnimmt. `width`: Vorschaubild
    in dieser Breite, sonst siehe output_size. Ohne Freigabe: ScreenCapturePermissionError, nie ein leeres Bild."""
    from . import macutil

    if not macutil.screen_capture_allowed():
        raise ScreenCapturePermissionError()
    layout = tuple((m["display_id"], m["left"], m["top"], m["width"], m["height"]) for m in monitors)
    exclude_ids = set(exclude_ids or ())
    for attempt in (1, 2):
        try:
            content = _cache.get(layout, exclude_ids)
            excluded = [content.windows[i] for i in exclude_ids if i in content.windows]
            result = []
            for pos, mon in enumerate(monitors, start=1):
                display = content.displays.get(mon["display_id"])
                if display is None:
                    continue    # gerade abgesteckt - der naechste Durchlauf liest die Monitore neu ein
                size = output_size(mon, width, max_width)
                image = cgimage_to_pil(_screenshot(display, excluded, size, thumbnail=width is not None))
                result.append((mon.get("monitor_id", pos), {k: mon[k] for k in ("left", "top", "width", "height")},
                               image))
            if not result:
                raise RuntimeError("Kein Bildschirm aufgenommen")
            return result
        except ScreenCapturePermissionError:
            raise
        except Exception:
            _cache.reset()          # veraltete Bildschirm-/Fensterobjekte: einmal frisch einlesen
            if attempt == 2:
                raise
    raise AssertionError("unerreichbar")
