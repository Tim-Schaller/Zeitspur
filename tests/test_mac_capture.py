"""Aufnahme am Mac: Freigabe, Monitorwechsel, Retina-Umrechnung beim Schwärzen, Fensterauswahl, Bildformate.

Die echten Fenster und Bildschirme des Testrechners fasst kein Test an: Fensterlisten und Bildschirmfotos kommen
aus Attrappen. Nur die Umwandlung von CGImage-Bildern läuft mit echten Quartz-Bildern im Speicher."""
import sys
import threading
import uuid

import pytest
from PIL import Image

from zeitspur import maccapture, macutil, timeutil, winutil
from zeitspur.capture import EXCLUDED_TITLE, CaptureLoop, CaptureState, OpenBlock, black_out, encode_webp
from zeitspur.config import Config

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Mac-Aufnahme")

RETINA = {"left": 0, "top": 0, "width": 1512, "height": 982}


def _loop(storage, monkeypatch, cfg=None):
    loop = CaptureLoop(cfg or Config(change_threshold=0.01), storage, None, threading.Event(), start_delay=0)
    monkeypatch.setattr(winutil, "is_session_locked", lambda: False)
    monkeypatch.setattr(winutil, "idle_seconds", lambda: 0.0)
    monkeypatch.setattr(winutil, "free_disk_bytes", lambda p: 10 ** 12)
    monkeypatch.setattr(winutil, "excluded_window_rects", lambda is_ex: [])
    monkeypatch.setattr(winutil, "excluded_window_ids", lambda is_ex: set())
    monkeypatch.setattr(timeutil, "now_ms", lambda: 1_767_261_600_000)
    return loop


def test_ohne_freigabe_wird_nichts_aufgenommen_und_klar_gemeldet(storage, monkeypatch):
    loop = _loop(storage, monkeypatch)
    monkeypatch.setattr(winutil, "screen_capture_allowed", lambda: False)
    monkeypatch.setattr(loop, "_screenshots", lambda: pytest.fail("ohne Freigabe kein Bildschirmfoto"))
    loop.tick()
    assert loop.state == CaptureState.ERROR and "Bildschirmaufnahme" in loop.state_detail
    assert "Systemeinstellungen" in loop.state_detail
    assert storage.entries_between(0, 10 ** 15) == []


def test_grab_all_verweigert_ohne_freigabe(monkeypatch):
    monkeypatch.setattr(macutil, "screen_capture_allowed", lambda: False)
    monkeypatch.setattr(maccapture, "_shareable_content", lambda: pytest.fail("ScreenCaptureKit nicht fragen"))
    with pytest.raises(maccapture.ScreenCapturePermissionError, match="Freigabe"):
        maccapture.grab_all([{"display_id": 1, "left": 0, "top": 0, "width": 10, "height": 10}])


def test_monitorwechsel_schliesst_bloecke_und_gibt_ausschluesse_weiter(storage, monkeypatch):
    loop = _loop(storage, monkeypatch)
    notebook = [{"left": 0, "top": 0, "width": 1512, "height": 982, "display_id": 1,
                 "pixel_width": 3024, "pixel_height": 1964}]
    docked = notebook + [{"left": 1512, "top": -200, "width": 2560, "height": 1440, "display_id": 7,
                          "pixel_width": 2560, "pixel_height": 1440}]
    current = {"mons": notebook}
    calls = []

    def fake_grab(monitors, exclude_ids=frozenset(), **kw):
        calls.append(([m["display_id"] for m in monitors], set(exclude_ids)))
        return [(i, {k: m[k] for k in ("left", "top", "width", "height")},
                 Image.new("RGB", (m["pixel_width"] // 8, m["pixel_height"] // 8))) for i, m in enumerate(monitors, 1)]

    monkeypatch.setattr(winutil, "monitors", lambda: current["mons"])
    monkeypatch.setattr(winutil, "excluded_window_ids", lambda is_ex: {4711})
    monkeypatch.setattr(maccapture, "grab_all", fake_grab)
    assert [m["width"] for _, m, _ in loop._screenshots()] == [1512]
    entry_id = storage.insert_entry(ts_start=1000, ts_end=1000, monitor_id=1, process_name="Pages",
                                    window_title="Dokument", exe_path=None, width=8, height=8,
                                    webp=encode_webp(Image.new("RGB", (8, 8)), 1920, 75)[0])
    loop._blocks[1] = OpenBlock(entry_id, 1000, 5000, "Pages", "Dokument")
    loop._screenshots()
    assert loop._blocks                                         # unverändert: Block bleibt offen
    current["mons"] = docked
    frames = loop._screenshots()
    assert [(i, m["left"], m["width"]) for i, m, _ in frames] == [(1, 0, 1512), (2, 1512, 2560)]
    assert loop._blocks == {}                                   # Nummern gehören evtl. zu anderen Bildschirmen
    assert calls[-1] == ([1, 7], {4711})


def test_schwaerzen_rechnet_punkte_in_retina_pixel_um():
    img = Image.new("RGB", (3024, 1964), (200, 200, 200))
    assert black_out(img, RETINA, [(100, 50, 300, 150)]) == 1
    px = img.load()
    assert px[200, 100] == (0, 0, 0) and px[599, 299] == (0, 0, 0)        # Punkte 100..300 -> Pixel 200..600
    assert px[199, 150] == (200, 200, 200) and px[600, 150] == (200, 200, 200)
    assert px[300, 99] == (200, 200, 200) and px[300, 300] == (200, 200, 200)


def test_schwaerzen_auf_zweitem_monitor_mit_negativem_ursprung():
    mon = {"left": -1920, "top": -300, "width": 1920, "height": 1080}       # links über dem Notebook, 1x
    img = Image.new("RGB", (1920, 1080), (90, 90, 90))
    assert black_out(img, mon, [(-1000, -300, -900, -200), (10, 10, 50, 50)]) == 1   # zweites liegt woanders
    px = img.load()
    assert px[920, 0] == (0, 0, 0) and px[1019, 99] == (0, 0, 0) and px[1020, 99] == (90, 90, 90)


def test_ausgeschlossenes_fenster_wird_im_retina_bild_geschwaerzt(storage, monkeypatch):
    """Ganzer Durchlauf: Rahmen in Punkten, Bild in Pixeln, Titel ersetzt - nichts vom Fenster bleibt stehen."""
    loop = _loop(storage, monkeypatch, Config(change_threshold=0.01, excluded_process_regex=["KeePass.*"]))
    keepass = winutil.WindowInfo(42, "Tresor.kdbx", 300, "KeePassXC", "/Applications/KeePassXC.app", (100, 100, 700, 500))
    monkeypatch.setattr(winutil, "excluded_window_rects", lambda is_ex: [keepass.rect] if is_ex(keepass) else [])
    monkeypatch.setattr(loop, "current_foreground", lambda: keepass)
    monkeypatch.setattr(loop, "_screenshots", lambda: [(1, dict(RETINA), Image.new("RGB", (3024, 1964), (250, 250, 250)))])
    loop.tick()
    row = storage.entries_between(0, 10 ** 15)[0]
    assert row["window_title"] == EXCLUDED_TITLE and row["process_name"] == "KeePassXC"
    import io

    stored = Image.open(io.BytesIO(storage.get_image(row["id"]))).convert("RGB")
    scale = stored.width / 1512
    l, t, r, b = (int(v * scale) for v in keepass.rect)
    inner = stored.crop((l + 2, t + 2, r - 2, b - 2))
    assert max(max(px) for px in inner.get_flattened_data()) < 16                     # schwarz (WebP-Rauschen erlaubt)
    assert min(stored.getpixel((l - 6, t - 6))) > 200                       # daneben unberührt


def _windows(*specs):
    out = []
    for i, (owner, title, layer, rect) in enumerate(specs, start=1):
        out.append({"id": i, "pid": 100 + hash(owner) % 1000, "owner": owner, "title": title, "layer": layer,
                    "alpha": 1.0, "rect": rect})
    return out


def test_popups_eines_ausgeschlossenen_fensters_werden_mit_geschwaerzt(monkeypatch):
    wins = _windows(
        ("Safari", "", 101, (300, 60, 600, 400)),                 # Vorschlagsliste der Adresszeile (ohne Titel)
        ("Safari", "Privates Fenster – Bank", 0, (0, 30, 1200, 900)),
        ("Safari", "Wetter", 0, (100, 100, 900, 800)),            # normales Fenster derselben App
        ("Mail", "Posteingang", 0, (50, 50, 600, 600)),
        ("Window Server", "Menubar", 24, (0, 0, 1512, 30)),
    )
    monkeypatch.setattr(macutil, "window_list", lambda: wins)
    monkeypatch.setattr(macutil, "_app_info", lambda pid, owner: (owner, f"/Applications/{owner}.app"))
    excluded = lambda w: "Privat" in w.title
    assert macutil.excluded_window_ids(excluded) == {1, 2}
    rects = macutil.excluded_window_rects(excluded)
    assert (300, 60, 600, 400) in rects                        # Popup ganz (liegt ganz vorn)
    assert (0, 30, 1200, 900) in rects                          # davor liegt nur das eigene Popup: ganz schwarz
    assert len(rects) == 2                                      # "Wetter" und Mail bleiben sichtbar


def test_fenster_davor_verdeckt_nur_mit_sicherem_rand(monkeypatch):
    wins = _windows(
        ("Pages", "Bericht", 0, (200, 200, 800, 700)),
        ("KeePassXC", "Tresor", 0, (0, 0, 1000, 900)),
    )
    monkeypatch.setattr(macutil, "window_list", lambda: wins)
    monkeypatch.setattr(macutil, "_app_info", lambda pid, owner: (owner, None))
    rects = macutil.excluded_window_rects(lambda w: w.process_name.startswith("KeePass"))
    covered = (200 + macutil.COVER_MARGIN, 200 + macutil.COVER_MARGIN, 800 - macutil.COVER_MARGIN,
               700 - macutil.COVER_MARGIN)
    area = sum((r[2] - r[0]) * (r[3] - r[1]) for r in rects)
    hole = (covered[2] - covered[0]) * (covered[3] - covered[1])
    assert area == 1000 * 900 - hole                            # nur der sicher verdeckte Kern bleibt frei
    for l, t, r, b in rects:                                    # kein Stück ragt in den Kern
        assert r <= covered[0] or l >= covered[2] or b <= covered[1] or t >= covered[3]


def test_systemfenster_zaehlen_nicht_als_vordergrund(monkeypatch):
    wins = _windows(("Window Server", "Menubar", 24, (0, 0, 1512, 30)), ("Dock", "", 20, (0, 0, 1512, 982)),
                    ("Numbers", "Haushalt", 0, (10, 40, 800, 600)), ("Mail", "Posteingang", 0, (0, 0, 900, 900)))
    monkeypatch.setattr(macutil, "window_list", lambda: wins)
    monkeypatch.setattr(macutil, "_app_info", lambda pid, owner: (owner, f"/Applications/{owner}.app"))
    mail_pid = wins[3]["pid"]
    monkeypatch.setattr(macutil, "_frontmost_pid", lambda: mail_pid)
    fg = macutil.foreground_window()
    assert (fg.process_name, fg.title, fg.rect, fg.exe_path) == ("Mail", "Posteingang", (0, 0, 900, 900),
                                                                  "/Applications/Mail.app")
    monkeypatch.setattr(macutil, "_frontmost_pid", lambda: 0)
    assert macutil.foreground_window().process_name == "Numbers"     # sonst das oberste gewöhnliche Fenster


def test_oberstes_fenster_je_monitor(monkeypatch):
    wins = _windows(("Mail", "Posteingang", 0, (0, 40, 1500, 900)),
                    ("Numbers", "Haushalt", 0, (1600, 0, 3000, 1200)),
                    ("Pages", "Brief", 0, (1700, 100, 2000, 400)))
    monkeypatch.setattr(macutil, "window_list", lambda: wins)
    monkeypatch.setattr(macutil, "_app_info", lambda pid, owner: (owner, None))
    mons = [{"monitor_id": 1, "left": 0, "top": 0, "width": 1512, "height": 982},
            {"monitor_id": 2, "left": 1512, "top": 0, "width": 2560, "height": 1440}]
    top = macutil.top_window_per_monitor(mons)
    assert top[1].process_name == "Mail" and top[2].process_name == "Numbers"


def test_kachelgriff_des_windowmanager_zaehlt_nicht(monkeypatch):
    """Gekachelte Fenster: macOS legt einen schmalen Griff (WindowManager) über die Fuge - ganz oben in der
    Fensterliste. Er darf weder Vordergrundfenster noch oberstes Fenster eines Monitors sein."""
    wins = _windows(("WindowManager", "Tiling Handle Window", 0, (1490, 0, 1534, 982)),
                    ("Mail", "Posteingang", 0, (0, 40, 1500, 900)),
                    ("Numbers", "Haushalt", 0, (1512, 0, 3000, 1200)))
    monkeypatch.setattr(macutil, "window_list", lambda: wins)
    monkeypatch.setattr(macutil, "_app_info", lambda pid, owner: (owner, None))
    monkeypatch.setattr(macutil, "_frontmost_pid", lambda: 0)
    mons = [{"monitor_id": 1, "left": 0, "top": 0, "width": 1512, "height": 982},
            {"monitor_id": 2, "left": 1512, "top": 0, "width": 2560, "height": 1440}]
    top = macutil.top_window_per_monitor(mons)
    assert top[1].process_name == "Mail" and top[2].process_name == "Numbers"
    assert macutil.foreground_window().process_name == "Mail"


@pytest.mark.parametrize("info, mode", [
    (2 | (2 << 12), "BGRX"),       # premultiplied first, 32 little  (ScreenCaptureKit)
    (6 | (2 << 12), "BGRX"),       # none skip first, 32 little
    (1, "RGBX"),                    # premultiplied last, Standard-Bytefolge
    (5, "RGBX"),
    (2, "XRGB"),
    (1 | (2 << 12), None),          # ungewöhnlich -> umzeichnen
])
def test_bitmap_formate(info, mode):
    assert maccapture._raw_mode(info, 32) == mode
    assert maccapture._raw_mode(info, 24) is None


@pytest.mark.parametrize("bitmap_info", [2 | (2 << 12), 1, 1 | (2 << 12)])
def test_cgimage_wird_farbtreu_umgewandelt(bitmap_info):
    import Quartz

    width, height = 7, 3     # krumme Breite: Zeilenlänge mit Polster
    space = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
    ctx = Quartz.CGBitmapContextCreate(None, width, height, 8, 0, space, bitmap_info)
    Quartz.CGContextSetRGBFillColor(ctx, 1.0, 0.0, 0.0, 1.0)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, width, height))
    Quartz.CGContextSetRGBFillColor(ctx, 0.0, 0.0, 1.0, 1.0)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, height - 1, 2, 1))   # Quartz: y nach oben -> oberste Zeile
    img = maccapture.cgimage_to_pil(Quartz.CGBitmapContextCreateImage(ctx))
    assert img.size == (width, height) and img.mode == "RGB"
    assert img.getpixel((0, 0)) == (0, 0, 255) and img.getpixel((1, 0)) == (0, 0, 255)
    assert img.getpixel((6, 2)) == (255, 0, 0) and img.getpixel((2, 0)) == (255, 0, 0)


def test_einzelinstanz_und_ereignisse():
    name = f"Local\\Zeitspur.Test.{uuid.uuid4().hex[:8]}"
    first, second = macutil.SingleInstance(name), macutil.SingleInstance(name)
    assert first.acquire() and not second.acquire()
    first.release()
    assert second.acquire()
    second.release()
    show, quit_ = f"{name}.Show", f"{name}.Quit"
    assert not macutil.signal_event(show)                          # noch niemand da
    handles = [macutil.create_event(show), macutil.create_event(quit_)]
    try:
        assert macutil.wait_for_events(handles, 10) is None
        assert macutil.signal_event(quit_)
        assert macutil.wait_for_events(handles, 1000) == 1
        assert macutil.wait_for_events(handles, 10) is None          # Auto-Reset
        assert macutil.signal_event(show) and macutil.signal_event(show)
        assert macutil.wait_for_events(handles, 1000) == 0
        assert macutil.wait_for_events(handles, 10) is None
    finally:
        for h in handles:
            macutil.close_handle(h)
    assert not macutil.signal_event(show)


def test_meldung_ja_nein_ueber_osascript(monkeypatch):
    import subprocess

    seen = {}

    def fake_run(args, **kw):
        seen["args"] = args
        return subprocess.CompletedProcess(args, 0, stdout="button returned:Ja\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert macutil._osascript_dialog('Text mit "Anführungszeichen"', "Zeitspur", 0x14) == macutil.IDYES
    args = seen["args"]
    script = " ".join(args[:args.index("--")])
    assert args[args.index("--") + 1:] == ['Text mit "Anführungszeichen"', "Zeitspur"]   # Text nie im Skript selbst
    assert "Anführungszeichen" not in script and "stop" in script and "system attribute" not in script


def test_osascript_bekommt_umlaute_unversehrt():
    """Echter osascript-Lauf (ohne Dialog): Texte mit Umlauten, Gedankenstrich und deutschen Anführungszeichen
    kommen unverändert an - über Umgebungsvariablen würden sie als MacRoman zerlegt („Schl√ºssel“)."""
    import subprocess

    text = "Der Schutzschlüssel fehlt im Schlüsselbund – „Zeitspur“ öffnen"
    out = subprocess.run(macutil.osascript_command("return (item 1 of argv) & \"|\" & (item 2 of argv)",
                                                   text, "Grüße"),
                         capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == f"{text}|Grüße"


def test_systemabfragen_liefern_typen():
    assert isinstance(macutil.idle_seconds(), float) and macutil.idle_seconds() >= 0
    assert isinstance(macutil.on_battery(), bool)
    assert isinstance(macutil.is_session_locked(), bool)
    assert isinstance(macutil.apps_use_dark_theme(), bool)
    layout = macutil.monitor_layout()
    if not layout:   # Bildschirm schläft: gilt als gesperrt, es gibt nichts aufzunehmen
        assert macutil.is_session_locked()
    assert all(len(r) == 4 and r[2] > r[0] and r[3] > r[1] for r in layout)
    assert all(m["pixel_width"] >= m["width"] for m in macutil.monitors())


def test_ohne_aktiven_bildschirm_gilt_die_sitzung_als_gesperrt(monkeypatch):
    import Quartz

    monkeypatch.setattr(Quartz, "CGSessionCopyCurrentDictionary", lambda: {"kCGSSessionOnConsoleKey": True})
    monkeypatch.setattr(macutil, "_active_displays", lambda: [])
    assert macutil.is_session_locked()
    monkeypatch.setattr(macutil, "_active_displays", lambda: [1])
    monkeypatch.setattr(Quartz, "CGDisplayIsAsleep", lambda d: False)
    assert not macutil.is_session_locked()
    monkeypatch.setattr(Quartz, "CGSessionCopyCurrentDictionary",
                        lambda: {"kCGSSessionOnConsoleKey": True, "CGSSessionScreenIsLocked": True})
    assert macutil.is_session_locked()
    monkeypatch.setattr(Quartz, "CGSessionCopyCurrentDictionary", lambda: {"kCGSSessionOnConsoleKey": False})
    assert macutil.is_session_locked()          # anderer Benutzer am Bildschirm


# --------------------------------------------------------------------------- zweistufige Aufnahme (Energie)

MONS = [{"left": 0, "top": 0, "width": 1512, "height": 982, "display_id": 1, "pixel_width": 3024, "pixel_height": 1964},
        {"left": 1512, "top": 0, "width": 2560, "height": 1440, "display_id": 7, "pixel_width": 2560,
         "pixel_height": 1440}]


class FakeScreens:
    """Liefert Vorschaubilder und Vollbilder aus festen Farben; zählt, was angefordert wurde."""

    def __init__(self):
        self.colors = {1: (240, 240, 240), 2: (30, 30, 30)}
        self.calls: list[tuple[str, list[int]]] = []

    def grab(self, monitors, *, thumbnail):
        self.calls.append(("thumb" if thumbnail else "full", [m["monitor_id"] for m in monitors]))
        out = []
        for m in monitors:
            size = (160, round(160 * m["height"] / m["width"])) if thumbnail else (1920, round(1920 * m["height"] / m["width"]))
            img = Image.new("RGB", size, self.colors[m["monitor_id"]])
            out.append((m["monitor_id"], {k: m[k] for k in ("left", "top", "width", "height")}, img))
        return out


class FakeOcr:
    def __init__(self):
        self.jobs = []

    def submit(self, entry_id, png):
        self.jobs.append(entry_id)
        return True


def _two_stage(storage, monkeypatch, *, battery=False, cfg=None):
    loop = CaptureLoop(cfg or Config(change_threshold=0.01), storage, FakeOcr(), threading.Event(), start_delay=0)
    monkeypatch.setattr(loop, "TWO_STAGE", True)
    for name, value in (("is_session_locked", lambda: False), ("idle_seconds", lambda: 0.0),
                        ("free_disk_bytes", lambda p: 10 ** 12), ("excluded_window_rects", lambda is_ex: []),
                        ("monitors", lambda: [dict(m) for m in MONS]), ("on_battery", lambda: battery),
                        ("top_window_per_monitor", lambda mons: {})):
        monkeypatch.setattr(winutil, name, value)
    screens = FakeScreens()
    monkeypatch.setattr(loop, "_grab", screens.grab)
    fg = winutil.WindowInfo(5, "Bericht", 50, "Pages", "/Applications/Pages.app", (10, 40, 900, 700))
    monkeypatch.setattr(loop, "current_foreground", lambda: fg)
    clock = {"ms": 1_767_261_600_000}
    monkeypatch.setattr(timeutil, "now_ms", lambda: clock["ms"])
    return loop, screens, clock


def test_unveraenderter_bildschirm_kostet_nur_ein_vorschaubild(storage, monkeypatch):
    loop, screens, clock = _two_stage(storage, monkeypatch)
    loop.tick()
    assert screens.calls == [("thumb", [1, 2]), ("full", [1, 2])]          # erster Takt: alles neu
    rows = storage.entries_between(0, 10 ** 15)
    assert len(rows) == 2 and {r["width"] for r in rows} == {1920} and len(loop.ocr.jobs) == 2
    screens.calls.clear()
    for _ in range(5):
        clock["ms"] += 5000
        loop.tick()
    assert screens.calls == [("thumb", [1, 2])] * 5                        # nie ein Vollbild
    assert len(storage.entries_between(0, 10 ** 15)) == 2
    loop.flush_extends()
    assert {r["ts_end"] for r in storage.entries_between(0, 10 ** 15)} == {clock["ms"]}


def test_nur_der_geaenderte_monitor_wird_voll_aufgenommen(storage, monkeypatch):
    loop, screens, clock = _two_stage(storage, monkeypatch)
    loop.tick()
    screens.calls.clear()
    clock["ms"] += 5000
    screens.colors[2] = (200, 60, 60)
    loop.tick()
    assert screens.calls == [("thumb", [1, 2]), ("full", [2])]
    assert len(storage.entries_between(0, 10 ** 15)) == 3


def test_im_akkubetrieb_kein_png_fuer_die_texterkennung(storage, monkeypatch):
    loop, screens, clock = _two_stage(storage, monkeypatch, battery=True)
    monkeypatch.setattr("zeitspur.capture.encode_png_gray", lambda img: pytest.fail("kein PNG im Akkubetrieb"))
    loop.tick()
    rows = storage.entries_between(0, 10 ** 15)
    assert len(rows) == 2 and loop.ocr.jobs == []
    assert all(r["ocr_status"] == 0 for r in rows)          # bleibt offen: wird am Netzteil nachgeholt


def test_akkubetrieb_halbiert_den_takt(storage, monkeypatch):
    loop, screens, clock = _two_stage(storage, monkeypatch, battery=True)
    waits = []

    class Stop:
        def wait(self, seconds):
            waits.append(seconds)
            return len(waits) > 1

        def is_set(self):
            return len(waits) > 1

    loop.stop_event = Stop()
    loop.start_delay = 0
    monkeypatch.setattr(loop, "tick", lambda: None)
    loop.run()
    assert waits[1] == pytest.approx(10.0, abs=0.2)


def test_vorschaubild_wird_vor_dem_vergleich_geschwaerzt(storage, monkeypatch):
    """Auch das Vorschaubild ist ein Bild: ein ausgeschlossenes Fenster darf darin nie unverdeckt stehen."""
    loop, screens, clock = _two_stage(storage, monkeypatch, cfg=Config(change_threshold=0.01,
                                                                       excluded_process_regex=["KeePass.*"]))
    keepass = winutil.WindowInfo(9, "Tresor", 60, "KeePassXC", None, (0, 0, 756, 982))   # linke Hälfte, Monitor 1
    monkeypatch.setattr(winutil, "excluded_window_rects", lambda is_ex: [keepass.rect] if is_ex(keepass) else [])
    seen = []
    real_is_changed = loop._diff.is_changed

    def spy(monitor_id, small):
        seen.append((monitor_id, small.copy()))
        return real_is_changed(monitor_id, small)

    monkeypatch.setattr(loop._diff, "is_changed", spy)
    loop.tick()
    thumb = dict(seen)[1]
    assert thumb.getpixel((10, 10)) == 0 and thumb.getpixel((150, 10)) > 200   # links schwarz, rechts hell
    assert loop.state_detail == "ausgeschlossene Fenster geschwärzt"


def test_ausgabegroesse_spart_pixel():
    retina = MONS[0]
    assert maccapture.output_size(retina, 160, 1920) == (160, 104)            # Vorschaubild
    assert maccapture.output_size(retina, None, 1920) == (1920, 1247)         # statt 3024 x 1964
    big = MONS[1]
    assert maccapture.output_size(big, None, 1920) == (2560, 1440)            # 1 Pixel je Punkt für die OCR
    hidpi = {**big, "pixel_width": 5120, "pixel_height": 2880}
    assert maccapture.output_size(hidpi, None, 1920) == (2560, 1440)
    small = {"left": 0, "top": 0, "width": 1280, "height": 800, "pixel_width": 1280}
    assert maccapture.output_size(small, None, 1920) == (1280, 800)           # nie mehr als die echten Pixel


def test_bildschirmliste_wird_nur_bei_bedarf_neu_gelesen(monkeypatch):
    class Obj:
        def __init__(self, i):
            self.i = i

        def displayID(self):
            return self.i

        def windowID(self):
            return self.i

    class Content:
        def __init__(self, windows):
            self._w = windows

        def displays(self):
            return [Obj(1)]

        def windows(self):
            return [Obj(i) for i in self._w]

    reads = []
    current = {"windows": [100, 200]}
    monkeypatch.setattr(maccapture, "_shareable_content", lambda: reads.append(1) or Content(current["windows"]))
    cache = maccapture._ContentCache()
    cache.get(("a",), set())
    cache.get(("a",), set())
    cache.get(("a",), {100})
    assert len(reads) == 1                                     # nichts Neues: kein erneutes Auslesen
    current["windows"] = [100, 200, 300]
    cache.get(("a",), {300})                                   # neues ausgeschlossenes Fenster
    cache.get(("b",), set())                                   # Monitore geändert
    assert len(reads) == 3


def test_meldung_wiederholen_abbrechen(monkeypatch):
    import subprocess

    answers = iter(["button returned:Wiederholen\n", "", "button returned:OK\n"])
    scripts = []

    def fake_run(args, **kw):
        scripts.append(" ".join(args[:args.index("--")]))
        return subprocess.CompletedProcess(args, 0, stdout=next(answers), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert macutil._osascript_dialog("Bitte Claude beenden", "Zeitspur", 0x35) == macutil.IDRETRY
    assert macutil._osascript_dialog("Bitte Claude beenden", "Zeitspur", 0x35) == macutil.IDCANCEL   # Esc
    assert 'buttons {"Abbrechen", "Wiederholen"} default button "Wiederholen"' in scripts[0]
    assert macutil._osascript_dialog("Fertig", "Zeitspur", 0x40) == macutil.IDOK


def test_einzelinstanz_unabhaengig_von_tmpdir(monkeypatch, tmp_path):
    """Ein Start aus einem Terminal mit eigenem $TMPDIR muss die laufende Instanz trotzdem sehen."""
    name = f"Local\\Zeitspur.Test.{uuid.uuid4().hex[:8]}"
    first = macutil.SingleInstance(name)
    assert first.acquire()
    try:
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        import tempfile

        monkeypatch.setattr(tempfile, "tempdir", None)
        assert not macutil.SingleInstance(name).acquire()
    finally:
        first.release()


def test_aufwand_wird_regelmaessig_protokolliert(storage, monkeypatch, caplog):
    import logging

    from zeitspur import capture

    loop, screens, clock = _two_stage(storage, monkeypatch)
    monkeypatch.setattr(loop, "COST_LOG_S", 0)
    cost = capture._CostLog(loop)
    loop.tick()
    with caplog.at_level(logging.INFO, logger="zeitspur.capture"):
        cost.after_tick()
    line = [r.getMessage() for r in caplog.records if "Aufnahme-Aufwand" in r.getMessage()]
    assert line and "1 Takte" in line[0] and "2 Vollbilder" in line[0]


def test_spiel_vorn_pausiert_die_aufnahme_ganz(storage, monkeypatch):
    from zeitspur import macgames

    loop, screens, clock = _two_stage(storage, monkeypatch)
    loop.tick()
    assert loop.state == CaptureState.RECORDING and len(storage.entries_between(0, 10 ** 15)) == 2
    spiel = winutil.WindowInfo(9, "Beispielspiel", 90, "Beispielspiel", "/Applications/Beispielspiel.app",
                               (0, 0, 3440, 1440))
    monkeypatch.setattr(loop, "current_foreground", lambda: spiel)
    monkeypatch.setattr(macgames, "is_game", lambda fg: fg is spiel)
    screens.calls.clear()
    for _ in range(3):
        clock["ms"] += 5000
        screens.colors[1] = (clock["ms"] // 5000 % 255, 0, 0)    # das Spielbild ändert sich in jedem Takt
        loop.tick()
    assert screens.calls == []                                   # nicht einmal ein Vorschaubild
    assert loop.state == CaptureState.GAME and loop.state_detail == "Beispielspiel"
    assert len(storage.entries_between(0, 10 ** 15)) == 2 and len(loop.ocr.jobs) == 2
    assert not loop._blocks                                      # offene Blöcke enden mit dem Spielbeginn
    # zurück in eine gewöhnliche App: die Aufnahme läuft wieder
    monkeypatch.setattr(macgames, "is_game", lambda fg: False)
    clock["ms"] += 5000
    loop.tick()
    assert loop.state == CaptureState.RECORDING and len(storage.entries_between(0, 10 ** 15)) == 4


def test_spielpause_laesst_sich_abschalten(storage, monkeypatch):
    from zeitspur import macgames

    loop, screens, clock = _two_stage(storage, monkeypatch, cfg=Config(change_threshold=0.01,
                                                                        pause_while_gaming=False))
    monkeypatch.setattr(macgames, "is_game", lambda fg: pytest.fail("ausgeschaltet: keine Spielerkennung"))
    loop.tick()
    assert loop.state == CaptureState.RECORDING and len(storage.entries_between(0, 10 ** 15)) == 2


def test_windows_spielpause_auch_bei_einstufiger_aufnahme(storage, monkeypatch):
    """Windows 1.0: die einstufige Aufnahme fragt wingames - ist ein Spiel vorn, wird nichts aufgenommen."""
    from zeitspur import capture, wingames

    loop, screens, clock = _two_stage(storage, monkeypatch)
    monkeypatch.setattr(loop, "TWO_STAGE", False)
    monkeypatch.setattr(capture.sys, "platform", "win32")
    monkeypatch.setattr(loop, "_capture_all", lambda fg, now_ms: pytest.fail("im Spiel keine Aufnahme"))
    monkeypatch.setattr(wingames, "is_game", lambda fg: True)
    loop.tick()
    assert loop.state == CaptureState.GAME


def test_spielpause_in_einstellungen_und_menueleiste():
    from zeitspur.capture import STATE_LABELS
    from zeitspur.config import ConfigError
    from zeitspur.timeline_ui.bridge import coerce_config

    assert Config().pause_while_gaming is True
    assert coerce_config({"pause_while_gaming": "false"}).pause_while_gaming is False
    with pytest.raises(ConfigError):
        Config(pause_while_gaming="ja").validate()
    assert STATE_LABELS[CaptureState.GAME] == "Pausiert, Spiel läuft"


def test_fokus_pausiert_die_aufnahme(storage, monkeypatch, focus_notify, data_dir):
    from zeitspur import macfocus

    loop, screens, clock = _two_stage(storage, monkeypatch)
    loop.tick()
    assert loop.state == CaptureState.RECORDING and len(storage.entries_between(0, 10 ** 15)) == 2
    focus_notify.set_state(macfocus.PAUSE)
    screens.calls.clear()
    clock["ms"] += 5000
    screens.colors[1] = (200, 0, 0)
    loop.tick()
    assert screens.calls == []                                   # nicht einmal ein Vorschaubild
    assert loop.state == CaptureState.FOCUS and loop.state_detail == macfocus.REASON_PAUSE
    assert not loop._blocks
    assert (data_dir / macfocus.STATE_FILE).read_text(encoding="ascii").strip() == "2"
    # Fokus aus: die Aufnahme läuft wieder
    focus_notify.set_state(macfocus.FREE)
    clock["ms"] += 5000
    loop.tick()
    assert loop.state == CaptureState.RECORDING and len(storage.entries_between(0, 10 ** 15)) == 4


def test_nur_in_einem_fokus_aufnehmen(storage, monkeypatch, focus_notify):
    from zeitspur import macfocus

    loop, screens, clock = _two_stage(storage, monkeypatch, cfg=Config(change_threshold=0.01,
                                                                        record_only_in_focus=True))
    loop.tick()                                                  # noch kein Fokus bekannt: keine Aufnahme
    assert screens.calls == [] and loop.state == CaptureState.FOCUS
    assert loop.state_detail == macfocus.REASON_NOT_ALLOWED
    focus_notify.set_state(macfocus.RECORD)
    clock["ms"] += 5000
    loop.tick()
    assert loop.state == CaptureState.RECORDING and len(storage.entries_between(0, 10 ** 15)) == 2
    focus_notify.set_state(macfocus.FREE)
    clock["ms"] += 5000
    loop.tick()
    assert loop.state == CaptureState.FOCUS and not loop._blocks


def test_fokuswechsel_in_der_pause_geht_nicht_verloren(storage, monkeypatch, focus_notify):
    from zeitspur import macfocus

    loop, screens, clock = _two_stage(storage, monkeypatch)
    loop.set_paused(True)
    loop.tick()
    focus_notify.set_state(macfocus.PAUSE)
    loop.tick()                                                  # von Hand pausiert: der Fokus wird trotzdem gelesen
    assert loop.state == CaptureState.PAUSED and loop._focus.state == macfocus.PAUSE
    loop.set_paused(False)
    loop.tick()
    assert loop.state == CaptureState.FOCUS and screens.calls == []


def test_ohne_zweistufige_aufnahme_kein_fokusabo(storage, monkeypatch, focus_notify):
    """Die einstufige Aufnahme (Windows) fragt nie nach dem Fokus."""
    loop, screens, clock = _two_stage(storage, monkeypatch)
    monkeypatch.setattr(loop, "TWO_STAGE", False)
    monkeypatch.setattr(loop, "_capture_all", lambda fg, now_ms: None)
    loop.tick()
    assert focus_notify.names == [] and loop._focus is None


def test_fokus_in_einstellungen_menueleiste_und_symbol():
    from zeitspur import macicons
    from zeitspur.capture import STATE_LABELS
    from zeitspur.config import ConfigError
    from zeitspur.timeline_ui.bridge import coerce_config

    assert Config().record_only_in_focus is False
    assert coerce_config({"record_only_in_focus": "true"}).record_only_in_focus is True
    with pytest.raises(ConfigError):
        Config(record_only_in_focus="ja").validate()
    assert STATE_LABELS[CaptureState.FOCUS] == "Pausiert durch Fokus"
    assert macicons.glyph_for(CaptureState.FOCUS) == "paused"
