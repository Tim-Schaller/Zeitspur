"""Bildschirmfotos am Mac ueber ScreenCaptureKit (statt mss).

mss nutzt am Mac CGWindowListCreateImage: Apple hat das abgekuendigt, es liefert nur Punkt- statt Pixelaufloesung
und ohne Bildschirmaufnahme-Freigabe still ein Bild mit nichts als dem Hintergrund. ScreenCaptureKit liefert die
volle Retina-Aufloesung und kann ausgeschlossene Fenster gar nicht erst aufnehmen: Sie fehlen im Bild, noch bevor
capture.py die Stelle schwaerzt.

Ohne Freigabe wird nie aufgenommen (ScreenCapturePermissionError) - kein leeres Bild landet in der Datenbank.
"""
from __future__ import annotations

import logging
import threading

from PIL import Image

log = logging.getLogger(__name__)

TIMEOUT_S = 10.0

PERMISSION_MESSAGE = ("Zeitspur hat keine Freigabe für Bildschirmaufnahmen. Bitte in den Systemeinstellungen unter "
                      "„Datenschutz & Sicherheit → Bildschirm- & Systemaudioaufnahme“ Zeitspur einschalten und "
                      "Zeitspur danach neu starten.")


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


def _screenshot(display, excluded_windows: list, pixel_size: tuple[int, int]):
    import ScreenCaptureKit as SCK

    flt = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, excluded_windows)
    cfg = SCK.SCStreamConfiguration.alloc().init()
    width, height = pixel_size
    cfg.setWidth_(width)
    cfg.setHeight_(height)
    cfg.setShowsCursor_(False)
    image, error = _wait(lambda h: SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
        flt, cfg, h))
    if error is not None or image is None:
        raise RuntimeError(f"Bildschirmfoto fehlgeschlagen: {error.localizedDescription() if error else 'leer'}")
    return image


def grab_all(monitors: list[dict], exclude_ids=frozenset()) -> list[tuple[int, dict, Image.Image]]:
    """Ein Bildschirmfoto je Monitor (Liste aus macutil.monitors(), Reihenfolge = Monitornummer 1, 2 ...).

    `exclude_ids`: Fensternummern, die ScreenCaptureKit gar nicht erst aufnimmt. Ohne Bildschirmaufnahme-Freigabe:
    ScreenCapturePermissionError, nie ein leeres Bild."""
    from . import macutil

    if not macutil.screen_capture_allowed():
        raise ScreenCapturePermissionError()
    content = _shareable_content()
    displays = {int(d.displayID()): d for d in content.displays()}
    excluded = [w for w in content.windows() if int(w.windowID()) in exclude_ids] if exclude_ids else []
    result = []
    for idx, mon in enumerate(monitors, start=1):
        display = displays.get(mon["display_id"])
        if display is None:
            continue    # gerade abgesteckt - der naechste Durchlauf liest die Monitore neu ein
        size = (mon.get("pixel_width") or int(display.width()), mon.get("pixel_height") or int(display.height()))
        image = cgimage_to_pil(_screenshot(display, excluded, size))
        result.append((idx, {k: mon[k] for k in ("left", "top", "width", "height")}, image))
    if not result:
        raise RuntimeError("Kein Bildschirm aufgenommen")
    return result
