"""Symbole für die Mac-Menüleiste: Schablonen-Bilder wie die des Systems.

macOS färbt Schablonen-Bilder (template images) selbst passend zur Menüleiste ein - weiß auf dunkler, schwarz
auf heller Leiste, gedimmt bei inaktiver Leiste. Gezeichnet wird deshalb nur die Deckkraft. Den Zustand trägt die
Form: Ring mit Bogen und Punkt (Aufnahme), Ring mit zwei Strichen (Pause), Ring mit Ausrufezeichen (Problem),
blasser Ring mit blassem Punkt (Ruhe: gesperrt, inaktiv, startet). Motiv wie das Programmsymbol (tray.py): der
Ring ist die Zeitachse, der Punkt die Aufnahme.
"""
from __future__ import annotations

from PIL import Image, ImageDraw

from .capture import CaptureState

SUPERSAMPLE = 8
DIM = 0.36          # Deckkraft des Grundrings und des Ruhe-Zustands

GLYPHS = ("recording", "paused", "problem", "rest")
STATE_GLYPH = {
    CaptureState.RECORDING: "recording",
    CaptureState.EXCLUDED: "recording",
    CaptureState.PAUSED: "paused",
    CaptureState.FOCUS: "paused",
    CaptureState.ERROR: "problem",
    CaptureState.NO_DISK: "problem",
}
# Farbe des Statuspunkts im Menü (das Symbol selbst bleibt einfarbig wie alle Systemsymbole)
GLYPH_COLORS = {"recording": (52, 168, 83), "paused": (244, 180, 0), "problem": (219, 68, 55),
                "rest": (140, 140, 140)}


def glyph_for(state: CaptureState) -> str:
    return STATE_GLYPH.get(state, "rest")


def draw_glyph(kind: str, px: int) -> Image.Image:
    """Schablone (schwarz, Deckkraft im Alphakanal) in px x px - 18 für 1x, 36 für Retina."""
    if kind not in GLYPHS:
        raise ValueError(kind)
    s = px * SUPERSAMPLE
    alpha = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(alpha)
    c = s / 2.0
    r = s * 0.40                      # Ring: 14,4 von 18 Punkten - so groß wie die Systemsymbole
    w = max(2, round(s * 0.10))       # Strichstärke ~1,8 Punkte
    box = [c - r, c - r, c + r, c + r]
    full, dim = 255, round(255 * DIM)

    def dot(x: float, y: float, radius: float, value: int) -> None:
        d.ellipse([x - radius, y - radius, x + radius, y + radius], fill=value)

    def bar(x0: float, y0: float, x1: float, y1: float, value: int) -> None:
        d.rounded_rectangle([x0, y0, x1, y1], radius=(x1 - x0) / 2, fill=value)

    if kind == "rest":
        d.arc(box, 0, 360, fill=dim, width=w)
        dot(c, c, s * 0.12, dim)
    else:
        d.arc(box, 0, 360, fill=dim, width=w)
        if kind == "recording":
            start, end = -96, 168     # offener Bogen wie im Programmsymbol, Enden abgerundet
            d.arc(box, start, end, fill=full, width=w)
            import math

            for angle in (start, end):
                a = math.radians(angle)
                rr = r - w / 2
                dot(c + rr * math.cos(a), c + rr * math.sin(a), w / 2, full)
            dot(c, c, s * 0.15, full)
        elif kind == "paused":
            bw, bh, gap = s * 0.10, s * 0.34, s * 0.07
            bar(c - gap - bw, c - bh / 2, c - gap, c + bh / 2, full)
            bar(c + gap, c - bh / 2, c + gap + bw, c + bh / 2, full)
        elif kind == "problem":
            bw = s * 0.10
            bar(c - bw / 2, c - s * 0.21, c + bw / 2, c + s * 0.06, full)
            dot(c, c + s * 0.17, bw * 0.62, full)
    alpha = alpha.resize((px, px), Image.Resampling.LANCZOS)
    image = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    image.putalpha(alpha)
    return image
