"""Gespräche am Mac - erkannt daran, dass eine App das Mikrofon benutzt. Gegenstück zu calls_local.py und
teams_local.py (dort aus der Registry von Windows).

Quelle: die Prozessobjekte von CoreAudio (macOS 14.4 und neuer) - dieselbe Angabe, aus der macOS den orangen
Mikrofon-Punkt in der Menüleiste speist. Je Prozess: PID, Bundle-Id und "nimmt gerade auf"
(kAudioProcessPropertyIsRunningInput). Mikrofon-Freigabe braucht Zeitspur dafür nicht, es nimmt nichts auf.
Ob dabei die Kamera lief, sagt CoreMediaIO (kCMIODevicePropertyDeviceIsRunningSomewhere) - nur je Gerät, nicht je
App; als Videogespräch gilt deshalb, wenn eine Kamera während des Gesprächs lief.

macOS hält keine Zeiten fest, nur den Moment. Der Beobachter fragt deshalb alle paar Sekunden nach (über
events_sync.PluginObserverThread) und merkt sich Beginn und Ende selbst. Kurze Unterbrechungen (MERGE_MS, etwa beim
Wechsel des Headsets) gehören zum selben Gespräch.

Energie: Je Blick zuerst nur "läuft irgendein Eingabegerät?" (rund 0,2 ms). Nur dann werden die Audio-Prozesse
einzeln gefragt, und die Kamera nur, solange ein Gespräch läuft.
"""
from __future__ import annotations

import ctypes
import json
import logging
import struct
import threading
from dataclasses import dataclass, field

from . import calls_local
from .calls_local import App
from .teams_local import MicUsage

log = logging.getLogger(__name__)

MERGE_MS = 30_000              # so kurz darf das Mikrofon aussetzen, ohne dass ein neues Gespräch beginnt
KEEP_ENDED_MS = 10 * 60_000    # so lange bleiben beendete Gespräche lesbar (alle Plugins sehen ihr Ende)
POLL_REUSE_MS = 2_000          # zwei Plugins im selben Takt: einmal fragen reicht

_CALL = "call"
# Bundle-Id (Anfang, klein geschrieben) -> App. Hilfsprozesse ("….helper") gehören zur App davor.
BUNDLES: tuple[tuple[str, App], ...] = (
    ("com.microsoft.teams", App("Microsoft Teams", _CALL)),
    ("us.zoom.", App("Zoom", _CALL)),
    ("com.tinyspeck.slackmacgap", App("Slack", _CALL)),
    ("cisco-systems.spark", App("Webex", _CALL)),
    ("com.webex.", App("Webex", _CALL)),
    ("com.cisco.webex", App("Webex", _CALL)),
    ("com.skype.", App("Skype", _CALL)),
    ("com.hnc.discord", App("Discord", _CALL)),
    ("org.whispersystems.signal-desktop", App("Signal", _CALL)),
    ("net.whatsapp.whatsapp", App("WhatsApp", _CALL)),
    ("desktop.whatsapp", App("WhatsApp", _CALL)),
    ("ru.keepcoder.telegram", App("Telegram", _CALL)),
    ("org.telegram.", App("Telegram", _CALL)),
    ("com.apple.facetime", App("FaceTime", _CALL)),
    ("com.apple.telephonyutilities", App("Telefon (iPhone)", _CALL)),
    ("com.3cx.", App("3CX", _CALL)),
    ("de.starface", App("STARFACE", _CALL)),
    ("com.logmein.", App("GoTo Meeting", _CALL)),
    ("com.ringcentral.", App("RingCentral", _CALL)),
    ("im.riot.", App("Element", _CALL)),
    ("org.jitsi.", App("Jitsi Meet", _CALL)),
    ("com.apple.safari", App("Safari", "browser")),
    ("com.apple.webkit.gpu", App("Safari", "browser")),       # Ton und Mikrofon von Safari laufen dort
    ("com.microsoft.edgemac", App("Edge", "browser")),
    ("com.google.chrome", App("Chrome", "browser")),
    ("org.mozilla.firefox", App("Firefox", "browser")),
    ("com.brave.browser", App("Brave", "browser")),
    ("com.vivaldi.vivaldi", App("Vivaldi", "browser")),
    ("com.operasoftware.opera", App("Opera", "browser")),
    ("company.thebrowser.browser", App("Arc", "browser")),
    ("com.teamviewer.", App("TeamViewer", "remote")),
    ("com.philandro.anydesk", App("AnyDesk", "remote")),
    ("com.apple.voicememos", App("Sprachmemos", "recording")),
    ("com.apple.quicktimeplayerx", App("QuickTime Player", "recording")),
    ("org.audacityteam.", App("Audacity", "recording")),
    ("com.obsproject.", App("OBS Studio", "recording")),
    ("com.openai.chat", App("ChatGPT", "voice")),
    ("com.anthropic.claude", App("Claude", "voice")),
    ("com.microsoft.copilot", App("Copilot", "voice")),
    ("com.apple.speechrecognitioncore", App("Diktat", "voice")),
    # Systemdienste: Siri-Erkennung, Steuerzentrale, Mediensteuerung, Geräuscherkennung ...
    ("com.apple.mediaremoteuiservice", App("macOS", "system")),
    ("com.apple.corespeech", App("macOS", "system")),
    ("com.apple.assistant", App("macOS", "system")),
    ("com.apple.siri", App("macOS", "system")),
    ("com.apple.controlcenter", App("macOS", "system")),
    ("com.apple.accessibility", App("macOS", "system")),
    ("com.apple.audio", App("macOS", "system")),
    ("com.apple.photo booth", App("Photo Booth", "system")),
)
# App -> Bundle-Id-Anfänge ihrer Fenster (für die Titel von Meeting-Tabs im Browser und Teams-Fenster)
WINDOW_BUNDLES = {
    "Safari": ("com.apple.safari",), "Edge": ("com.microsoft.edgemac",), "Chrome": ("com.google.chrome",),
    "Firefox": ("org.mozilla.firefox",), "Brave": ("com.brave.browser",), "Vivaldi": ("com.vivaldi.vivaldi",),
    "Opera": ("com.operasoftware.opera",), "Arc": ("company.thebrowser.browser",),
    "Microsoft Teams": ("com.microsoft.teams",),
}


def identify(bundle: str | None, process_name: str | None) -> App:
    """App zu einem Audio-Prozess. Unbekannte Apps heißen wie ihr Programm (ohne "Helper")."""
    b = (bundle or "").lower()
    for prefix, app in BUNDLES:
        if b.startswith(prefix):
            return app
    name = (process_name or "").strip()
    for suffix in (" Helper (Renderer)", " Helper (GPU)", " Helper (Plugin)", " Helper"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    if not name and b:
        name = b.rsplit(".", 1)[-1]
    return App(name or "Unbekannte App", "other")


# ---------------------------------------------------------------- CoreAudio / CoreMediaIO

def _fourcc(code: str) -> int:
    return struct.unpack(">I", code.encode("ascii"))[0]


class _Address(ctypes.Structure):
    _fields_ = [("mSelector", ctypes.c_uint32), ("mScope", ctypes.c_uint32), ("mElement", ctypes.c_uint32)]


SYSTEM_OBJECT = 1
GLOBAL, INPUT = _fourcc("glob"), _fourcc("inpt")
DEVICES, PROCESSES = _fourcc("dev#"), _fourcc("prs#")
RUNNING_SOMEWHERE, STREAMS = _fourcc("gone"), _fourcc("stm#")
PROCESS_PID, PROCESS_BUNDLE, PROCESS_INPUT = _fourcc("ppid"), _fourcc("pbid"), _fourcc("piri")


class _CoreAudio:
    """Die paar Abfragen, die es braucht - per ctypes, ohne zusätzliches Paket."""

    def __init__(self) -> None:
        self.ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        sig = [ctypes.c_uint32, ctypes.POINTER(_Address), ctypes.c_uint32, ctypes.c_void_p]
        self.ca.AudioObjectGetPropertyDataSize.argtypes = sig + [ctypes.POINTER(ctypes.c_uint32)]
        self.ca.AudioObjectGetPropertyData.argtypes = sig + [ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        self.cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        self.cf.CFRelease.argtypes = [ctypes.c_void_p]
        self._inputs: dict[int, bool] = {}
        try:
            self.cmio = ctypes.CDLL("/System/Library/Frameworks/CoreMediaIO.framework/CoreMediaIO")
            self.cmio.CMIOObjectGetPropertyDataSize.argtypes = sig + [ctypes.POINTER(ctypes.c_uint32)]
            self.cmio.CMIOObjectGetPropertyData.argtypes = sig + [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                                                  ctypes.c_void_p]
        except OSError:
            self.cmio = None

    def _ids(self, obj: int, selector: int, scope: int = GLOBAL) -> list[int]:
        addr = _Address(selector, scope, 0)
        size = ctypes.c_uint32(0)
        if self.ca.AudioObjectGetPropertyDataSize(obj, ctypes.byref(addr), 0, None, ctypes.byref(size)):
            return []
        buf = (ctypes.c_uint32 * max(1, size.value // 4))()
        if self.ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None, ctypes.byref(size), buf):
            return []
        return list(buf[: size.value // 4])

    def _u32(self, obj: int, selector: int) -> int | None:
        addr = _Address(selector, GLOBAL, 0)
        value, size = ctypes.c_uint32(0), ctypes.c_uint32(4)
        if self.ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(value)):
            return None
        return value.value

    def _string(self, obj: int, selector: int) -> str | None:
        addr = _Address(selector, GLOBAL, 0)
        ref, size = ctypes.c_void_p(), ctypes.c_uint32(ctypes.sizeof(ctypes.c_void_p))
        if self.ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(ref)):
            return None
        if not ref.value:
            return None
        try:
            buf = ctypes.create_string_buffer(512)
            ok = self.cf.CFStringGetCString(ref, buf, 512, 0x08000100)    # kCFStringEncodingUTF8
            return buf.value.decode("utf-8", "replace") if ok else None
        finally:
            self.cf.CFRelease(ref)

    def processes_supported(self) -> bool:
        addr = _Address(PROCESSES, GLOBAL, 0)
        size = ctypes.c_uint32(0)
        return self.ca.AudioObjectGetPropertyDataSize(SYSTEM_OBJECT, ctypes.byref(addr), 0, None,
                                                      ctypes.byref(size)) == 0

    def input_running(self) -> bool:
        """Läuft irgendein Eingabegerät (Mikrofon, Headset, virtuelles Gerät)?"""
        devices = self._ids(SYSTEM_OBJECT, DEVICES)
        running = False
        for dev in devices:
            if dev not in self._inputs:
                self._inputs[dev] = bool(self._ids(dev, STREAMS, INPUT))
            if self._inputs[dev] and self._u32(dev, RUNNING_SOMEWHERE):
                running = True
        for gone in set(self._inputs) - set(devices):
            del self._inputs[gone]
        return running

    def input_processes(self) -> list[tuple[int, str | None]]:
        """(PID, Bundle-Id) aller Prozesse, die gerade aufnehmen."""
        out = []
        for proc in self._ids(SYSTEM_OBJECT, PROCESSES):
            if self._u32(proc, PROCESS_INPUT):
                out.append((self._u32(proc, PROCESS_PID) or 0, self._string(proc, PROCESS_BUNDLE)))
        return out

    def camera_running(self) -> bool:
        if self.cmio is None:
            return False
        addr = _Address(DEVICES, GLOBAL, 0)
        size = ctypes.c_uint32(0)
        if self.cmio.CMIOObjectGetPropertyDataSize(SYSTEM_OBJECT, ctypes.byref(addr), 0, None, ctypes.byref(size)):
            return False
        n = size.value // 4
        buf = (ctypes.c_uint32 * max(1, n))()
        used = ctypes.c_uint32(0)
        if self.cmio.CMIOObjectGetPropertyData(SYSTEM_OBJECT, ctypes.byref(addr), 0, None, size.value,
                                               ctypes.byref(used), buf):
            return False
        for dev in buf[: used.value // 4]:
            a = _Address(RUNNING_SOMEWHERE, GLOBAL, 0)
            value, got = ctypes.c_uint32(0), ctypes.c_uint32(0)
            if not self.cmio.CMIOObjectGetPropertyData(dev, ctypes.byref(a), 0, None, 4, ctypes.byref(got),
                                                       ctypes.byref(value)) and value.value:
                return True
        return False


def _process_name(pid: int) -> str | None:
    try:
        from AppKit import NSRunningApplication
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None and app.localizedName():
            return str(app.localizedName())
    except Exception:
        pass
    try:
        import psutil
        return psutil.Process(pid).name()
    except Exception:
        return None


# ---------------------------------------------------------------- Beobachter

@dataclass
class Session:
    app: App
    start_ms: int
    last_seen_ms: int
    stop_ms: int | None = None              # None: läuft noch
    pids: set[int] = field(default_factory=set)
    video: bool = False

    def usage(self) -> MicUsage:
        return MicUsage(app=self.app.name, start_ms=self.start_ms, stop_ms=self.stop_ms)


class MicTracker:
    """Merkt sich, welche App seit wann das Mikrofon benutzt. Eine Instanz für alle Plugins (TRACKER)."""

    def __init__(self, audio=None, name_of=_process_name) -> None:
        self._audio = audio
        self._name_of = name_of
        self._sessions: dict[str, Session] = {}
        self._last_poll: int | None = None
        self._lock = threading.Lock()

    def _api(self):
        if self._audio is None:
            self._audio = _CoreAudio()
        return self._audio

    def supported(self) -> bool:
        try:
            return self._api().processes_supported()
        except OSError:
            return False

    def poll(self, now_ms: int) -> list[Session]:
        """Einmal hinsehen; liefert laufende und kürzlich beendete Gespräche (älteste zuerst)."""
        with self._lock:
            if self._last_poll is None or not (0 <= now_ms - self._last_poll < POLL_REUSE_MS):
                self._poll(now_ms)
                self._last_poll = now_ms
            return sorted(self._sessions.values(), key=lambda s: s.start_ms)

    def _poll(self, now_ms: int) -> None:
        api = self._api()
        active: dict[str, tuple[App, set[int]]] = {}
        open_sessions = any(s.stop_ms is None for s in self._sessions.values())
        if api.input_running() or open_sessions:
            for pid, bundle in api.input_processes():
                app = identify(bundle, None if bundle else self._name_of(pid))
                if app.kind == "other" and bundle:
                    app = identify(bundle, self._name_of(pid))
                entry = active.setdefault(app.name, (app, set()))
                entry[1].add(pid)
        camera = api.camera_running() if active else False
        for key, (app, pids) in active.items():
            s = self._sessions.get(key)
            if s is not None and (s.stop_ms is None or now_ms - s.stop_ms <= MERGE_MS):
                s.stop_ms, s.last_seen_ms = None, now_ms        # läuft weiter oder kurz unterbrochen
                s.pids |= pids
            else:
                s = self._sessions[key] = Session(app, now_ms, now_ms, None, set(pids))
            s.video = s.video or camera
        for key, s in list(self._sessions.items()):
            if key in active:
                continue
            if s.stop_ms is None:
                s.stop_ms = s.last_seen_ms            # zuletzt gesehen - genauer weiß es niemand
            elif now_ms - s.stop_ms > KEEP_ENDED_MS:
                del self._sessions[key]

    def usages(self, now_ms: int, app_name: str | None = None) -> list[MicUsage]:
        """Für teams_local.CallRecorder: Mikrofon-Nutzungen (laufend: stop_ms None). Ein Ende zählt erst, wenn es
        länger als MERGE_MS her ist - sonst könnte das Gespräch gleich weiterlaufen."""
        out = []
        for s in self.poll(now_ms):
            if app_name and s.app.name != app_name:
                continue
            settled = s.stop_ms is not None and now_ms - s.stop_ms > MERGE_MS
            out.append(MicUsage(app=s.app.name, start_ms=s.start_ms, stop_ms=s.stop_ms if settled else None))
        return out


TRACKER = MicTracker()


def window_titles(app_name: str) -> list[str]:
    """Titel aller sichtbaren Fenster einer App (auch der nicht vorne liegenden), private Fenster ausgenommen."""
    from . import macbrowsers, macutil

    prefixes = WINDOW_BUNDLES.get(app_name, ())
    if not prefixes:
        return []
    titles: list[str] = []
    try:
        windows = macutil.window_list()
    except Exception:
        log.debug("Fenster liessen sich nicht aufzählen", exc_info=True)
        return []
    private_marks = tuple(" " + m for m in set(macbrowsers.CHROMIUM_BROWSERS.values()))
    for w in windows:
        if w.get("layer", 0) != 0 or not w.get("title") or w["title"].endswith(private_marks):
            continue                     # private Fenster tragen ihre Kennung am Ende (macutil._mark_private)
        bundle = (macutil._bundle_id(w["pid"]) or "").lower()
        if bundle.startswith(prefixes) and w["title"] not in titles:
            titles.append(w["title"])
    return titles


class CallsRecorder:
    """Wie calls_local.CallsRecorder: schreibt jede Mikrofon-Nutzung als Gespräch mit, Zeiten vom MicTracker.

    Ein laufendes Gespräch wird bei jedem Blick verlängert (in_progress), ein beendetes einmal mit seinem Ende
    abgeschlossen - erst wenn feststeht, dass es nicht gleich weiterläuft (MERGE_MS).
    """

    def __init__(self, tracker: MicTracker | None = None, read_titles=window_titles) -> None:
        self._tracker = tracker or TRACKER
        self._titles = read_titles
        self._final: set[str] = set()

    def observe(self, storage, now_ms: int, *, titles_allowed: bool = True, ignore: list[str] = (),
                include_other: bool = True, skip_teams: bool = False) -> int:
        ignored = {i.strip().lower() for i in ignore if i.strip()}
        written = 0
        for s in self._tracker.poll(now_ms):
            app = s.app
            if app.kind == "system" or app.name.lower() in ignored:
                continue
            if not include_other and app.kind not in ("call", "browser"):
                continue
            if skip_teams and app.name == "Microsoft Teams":
                continue   # erfasst "Teams-Gespräche (lokal)" - samt Gegenüber
            row_id = f"mic-{calls_local._short(app.name)}-{s.start_ms}"
            if row_id in self._final:
                continue
            settled = s.stop_ms is not None and now_ms - s.stop_ms > MERGE_MS
            end = now_ms if s.stop_ms is None else s.stop_ms
            if end - s.start_ms < calls_local.MIN_SESSION_MS:
                if settled:
                    self._final.add(row_id)
                continue
            stored = storage.event_by_ext_id(calls_local.SOURCE, row_id, s.start_ms)
            old = json.loads(stored["extra"] or "{}") if stored else {}
            if stored and settled and not old.get("in_progress"):
                self._final.add(row_id)          # schon abgeschlossen gespeichert (z. B. vor einem Neustart)
                continue
            titles = list(old.get("window_titles") or [])
            if s.stop_ms is None and titles_allowed and app.kind == "browser":
                for t in self._titles(app.name):
                    if calls_local.MEETING_TITLE.search(t):
                        cleaned = calls_local.clean_browser_title(t)
                        if cleaned and cleaned not in titles:
                            titles.append(cleaned)
            usage = MicUsage(app=app.name, start_ms=s.start_ms, stop_ms=s.stop_ms if settled else None)
            storage.upsert_event(calls_local.SOURCE, calls_local.build_row(
                app.name, app, usage, end, video=bool(old.get("video")) or s.video, titles=titles))
            written += 1
            if settled:
                self._final.add(row_id)
        return written


def describe_recent(tracker: MicTracker | None = None) -> str:
    """Für "Verbindung testen": was gerade das Mikrofon benutzt."""
    from . import timeutil

    sessions = [s for s in (tracker or TRACKER).poll(timeutil.now_ms()) if s.app.kind != "system"]
    running = [s.app.name for s in sessions if s.stop_ms is None]
    if running:
        return "Bereit. Gerade am Mikrofon: " + ", ".join(running) + " – das Gespräch wird erfasst."
    return "Bereit. Gerade benutzt keine App das Mikrofon – das nächste Gespräch wird erfasst."


def access_reason(tracker: MicTracker | None = None) -> str | None:
    tracker = tracker or TRACKER
    if not tracker.supported():
        return "Braucht macOS 14.4 oder neuer (Mikrofon-Nutzung je App)."
    return None
