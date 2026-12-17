"""Zeitstrahl am Mac: so selten wie möglich nachfragen und neu zeichnen.

WebKit lässt nach jeder Änderung an der Seite den Bildschirmtakt (CVDisplayLink) noch Sekunden weiterlaufen.
Gemessen am 17.12.2026: Schon derselbe Text alle 5 s neu geschrieben hielt den Prozess bei rund 35 Weckrufen pro
Sekunde, das offene Fenster mit dem bisherigen Nachfragen bei 65 bis 150, ohne Nachfragen unter 1. Diese Tests
führen die kleinen Entscheidungsfunktionen aus app.js mit Node aus (ohne Node: übersprungen) und prüfen, dass
Windows davon nichts merkt.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[1] / "zeitspur" / "timeline_ui" / "app.js"
NODE = shutil.which("node")


def _function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    depth, i = 0, src.index("{", start)
    while True:
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]


def _run(scenario: str) -> dict:
    src = APP_JS.read_text(encoding="utf-8")
    const = re.search(r"const MAC_BACKGROUND_POLL_MS = \d+;", src).group(0)
    funcs = "\n".join(_function(src, n) for n in ("isMac", "put", "macInBackground", "macPollDue"))
    script = f"""
const state = {{ info: null, lastPoll: 0 }};
let hidden = false, focus = true, now = 10000000;
const document = {{ get hidden() {{ return hidden; }}, hasFocus: () => focus }};
Date.now = () => now;
{const}
{funcs}
const out = {{}};
{scenario}
console.log(JSON.stringify(out));
"""
    res = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js nicht installiert")


def test_windows_fragt_und_schreibt_wie_bisher():
    out = _run("""
state.info = { platform: undefined };
hidden = true; focus = false;
out.due = [macPollDue(), macPollDue(), macPollDue()];
const node = { writes: 0, v: "a", get text() { return this.v; }, set text(x) { this.writes++; this.v = x; } };
put(node, "text", "a"); put(node, "text", "a");
out.writes = node.writes;
""")
    assert out == {"due": [True, True, True], "writes": 2}   # auch verdeckt und unverändert: wie bisher


def test_mac_schreibt_nur_aenderungen():
    out = _run("""
state.info = { platform: "mac" };
const node = { writes: 0, v: "a", get text() { return this.v; }, set text(x) { this.writes++; this.v = x; } };
put(node, "text", "a"); out.same = node.writes;
put(node, "text", "b"); put(node, "text", "b"); out.changed = node.writes;
""")
    assert out == {"same": 0, "changed": 1}


def test_mac_fragt_bei_unsichtbarem_fenster_nicht():
    out = _run("""
state.info = { platform: "mac" };
hidden = true;
out.hidden = [macPollDue(), macPollDue()];
hidden = false;
out.front = [macPollDue(), macPollDue()];
""")
    assert out == {"hidden": [False, False], "front": [True, True]}   # vorn: alle 5 s wie unter Windows


def test_mac_im_hintergrund_einmal_pro_minute():
    out = _run("""
state.info = { platform: "mac" };
focus = false;
out.bg = [macPollDue()];                       // erste Abfrage im Hintergrund
for (let s = 5; s <= 120; s += 5) { now += 5000; out.bg.push(macPollDue()); }
out.inBackground = macInBackground();
""")
    due_at = [i * 5 for i, due in enumerate(out["bg"]) if due]
    assert due_at == [0, 60, 120] and out["inBackground"] is True


def test_abfrage_und_tagesansicht_beachten_die_mac_regeln():
    """pollState fragt macPollDue VOR dem Aufruf an Python; die Tagesansicht zeichnet am Mac weder bei
    verstecktem Fenster noch im Hintergrund außer der Reihe neu; die Jetzt-Linie springt nur ganze Pixel."""
    src = APP_JS.read_text(encoding="utf-8")
    poll = _function(src, "pollState")
    assert poll.index("macPollDue()") < poll.index("get_state")
    day = _function(src, "refreshTodayIfChanged")
    assert "document.hidden" in day and "macInBackground() && !withPoll" in day
    assert day.index("document.hidden") < day.index("get_day")
    marker = _function(src, "updateNowMarker")
    assert "Math.round(xAtTime(now))" in marker and 'put(marker.style, "left"' in marker
