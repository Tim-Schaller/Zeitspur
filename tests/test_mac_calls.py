"""Gespräche am Mac: Mikrofon je App aus CoreAudio -> Gespräche (Zeiten, Video, Teams mit Gegenüber).

CoreAudio wird nachgebaut - ein echter Mikrofon-Zugriff würde eine macOS-Rückfrage auslösen."""
import json
import sys

import pytest

from zeitspur import maccalls, plugins, teams_local
from zeitspur.calls_local import App

S = 1_000
T = 1_790_000_000_000


class FakeAudio:
    """Was CoreAudio gerade meldet: {pid: bundle} am Mikrofon, Kamera an/aus."""

    def __init__(self):
        self.procs: dict[int, str | None] = {}
        self.camera = False
        self.process_queries = 0

    def processes_supported(self):
        return True

    def input_running(self):
        return bool(self.procs)

    def input_processes(self):
        self.process_queries += 1
        return list(self.procs.items())

    def camera_running(self):
        return self.camera


@pytest.fixture
def audio():
    return FakeAudio()


@pytest.fixture
def tracker(audio):
    return maccalls.MicTracker(audio=audio, name_of=lambda pid: {77: "Superphone Helper"}.get(pid))


def _events(storage, source):
    return [e for e in storage.events_between(T - 1, T + 10 ** 8) if e["source"] == source]


def test_apps_werden_an_der_bundle_id_erkannt():
    assert maccalls.identify("us.zoom.xos", None) == App("Zoom", "call")
    assert maccalls.identify("com.microsoft.teams2.helper", None) == App("Microsoft Teams", "call")
    assert maccalls.identify("com.apple.WebKit.GPU", None) == App("Safari", "browser")
    assert maccalls.identify("com.google.Chrome.helper", None).kind == "browser"
    assert maccalls.identify("com.apple.MediaRemoteUIService", None).kind == "system"
    assert maccalls.identify("com.example.superphone", "Superphone Helper") == App("Superphone", "other")
    assert maccalls.identify(None, None) == App("Unbekannte App", "other")


def test_ohne_laufendes_mikrofon_werden_die_prozesse_gar_nicht_gefragt(tracker, audio):
    for i in range(10):
        assert tracker.poll(T + i * 5 * S) == []
    assert audio.process_queries == 0


def test_gespraech_mit_kurzer_pause_und_video(tracker, audio, storage):
    rec = maccalls.CallsRecorder(tracker, read_titles=lambda app: [])
    audio.procs = {11: "us.zoom.xos", 12: "us.zoom.xos"}                  # zwei Prozesse, ein Gespräch
    rec.observe(storage, T)
    audio.camera = True
    rec.observe(storage, T + 60 * S)
    audio.procs = {}
    rec.observe(storage, T + 65 * S)                                        # 10 s weg: gehört noch dazu
    audio.procs = {11: "us.zoom.xos"}
    rec.observe(storage, T + 75 * S)
    rows = _events(storage, "calls_local")
    assert len(rows) == 1 and json.loads(rows[0]["extra"])["in_progress"] is True
    audio.procs = {}
    rec.observe(storage, T + 80 * S)                                        # Ende, aber noch nicht sicher
    assert json.loads(_events(storage, "calls_local")[0]["extra"])["in_progress"] is True
    assert rec.observe(storage, T + 120 * S) == 1                           # jetzt abgeschlossen
    row = _events(storage, "calls_local")[0]
    extra = json.loads(row["extra"])
    assert (row["ts_start"], row["ts_end"]) == (T, T + 75 * S)              # zuletzt gesehen
    assert row["subject"] == "Gespräch: Zoom mit Video" and row["category"] == "conversation"
    assert extra["in_progress"] is False and extra["video"] is True
    assert rec.observe(storage, T + 125 * S) == 0                           # fertig, nie wieder angefasst


def test_neues_gespraech_nach_laengerer_pause(tracker, audio, storage):
    rec = maccalls.CallsRecorder(tracker, read_titles=lambda app: [])
    audio.procs = {11: "com.apple.FaceTime"}
    rec.observe(storage, T)
    rec.observe(storage, T + 60 * S)
    audio.procs = {}
    rec.observe(storage, T + 65 * S)
    rec.observe(storage, T + 200 * S)
    audio.procs = {11: "com.apple.FaceTime"}
    rec.observe(storage, T + 300 * S)
    rec.observe(storage, T + 400 * S)
    rows = sorted(_events(storage, "calls_local"), key=lambda r: r["ts_start"])
    assert [(r["ts_start"], r["ts_end"]) for r in rows] == [(T, T + 60 * S), (T + 300 * S, T + 400 * S)]


def test_filter_system_kurz_ausgelassen_und_teams(tracker, audio, storage):
    rec = maccalls.CallsRecorder(tracker, read_titles=lambda app: [])
    audio.procs = {1: "com.apple.MediaRemoteUIService", 2: "com.apple.VoiceMemos", 3: "com.microsoft.teams2",
                   4: "com.anthropic.claudefordesktop"}
    rec.observe(storage, T, ignore=["Claude"], skip_teams=True)
    rec.observe(storage, T + 60 * S, ignore=["Claude"], skip_teams=True)
    assert [r["subject"] for r in _events(storage, "calls_local")] == ["Aufnahme: Sprachmemos"]
    rec2 = maccalls.CallsRecorder(maccalls.MicTracker(audio=audio), read_titles=lambda app: [])
    rec2.observe(storage, T + 61 * S, include_other=False)
    rec2.observe(storage, T + 120 * S, include_other=False)
    assert "Gespräch: Microsoft Teams" in [r["subject"] for r in _events(storage, "calls_local")]


def test_meeting_im_browser_mit_tab_titel(tracker, audio, storage):
    titles = {"Safari": ["Meet – abc-defg-hij", "Online-Banking"]}
    rec = maccalls.CallsRecorder(tracker, read_titles=lambda app: titles.get(app, []))
    audio.procs = {9: "com.apple.WebKit.GPU"}
    rec.observe(storage, T)
    rec.observe(storage, T + 60 * S)
    row = _events(storage, "calls_local")[0]
    assert row["subject"] == "Gespräch im Browser (Safari): Meet – abc-defg-hij"
    assert json.loads(row["extra"])["window_titles"] == ["Meet – abc-defg-hij"]
    rec.observe(storage, T + 120 * S, titles_allowed=False)               # pausiert: keine neuen Titel
    titles["Safari"] = ["Zoom – Zweites Meeting"]
    rec.observe(storage, T + 180 * S, titles_allowed=False)
    assert json.loads(_events(storage, "calls_local")[0]["extra"])["window_titles"] == ["Meet – abc-defg-hij"]


def test_teams_lokal_mit_gegenueber_aus_dem_fenstertitel(tracker, audio, storage):
    now = [T]
    rec = teams_local.CallRecorder(read_usage=lambda: tracker.usages(now[0], "Microsoft Teams"),
                                   read_titles=lambda: ["Anruf mit Max Mustermann | Microsoft Teams"])
    audio.procs = {5: "com.microsoft.teams2", 6: "us.zoom.xos"}
    for t in (T, T + 60 * S, T + 120 * S):
        now[0] = t
        rec.observe(storage, t)
    audio.procs = {}
    for t in (T + 125 * S, T + 200 * S):
        now[0] = t
        rec.observe(storage, t)
    rows = _events(storage, "teams_local")
    assert len(rows) == 1
    assert rows[0]["subject"] == "Teams-Gespräch: Anruf mit Max Mustermann"
    assert (rows[0]["ts_start"], rows[0]["ts_end"]) == (T, T + 120 * S)
    assert json.loads(rows[0]["extra"])["in_progress"] is False


def test_zwei_plugins_im_selben_takt_fragen_coreaudio_einmal(tracker, audio):
    audio.procs = {11: "us.zoom.xos"}
    tracker.poll(T)
    tracker.poll(T + 1 * S)
    assert audio.process_queries == 1


@pytest.mark.skipif(sys.platform != "darwin", reason="CoreAudio")
def test_coreaudio_laesst_sich_ohne_rueckfrage_abfragen():
    """Nur Geräte- und Prozessliste (kein Mikrofon-Zugriff, keine macOS-Rückfrage)."""
    api = maccalls._CoreAudio()
    assert api.processes_supported()
    assert isinstance(api.input_running(), bool)
    assert all(isinstance(pid, int) for pid, _ in api.input_processes())


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac-Plugins")
def test_plugins_nutzen_den_mac_beobachter():
    calls, teams = plugins.get("calls_local"), plugins.get("teams_local")
    assert calls.mac and teams.mac and calls.lane == teams.lane == "Gespräche"
    assert type(calls._rec()).__module__ == "zeitspur.maccalls"
