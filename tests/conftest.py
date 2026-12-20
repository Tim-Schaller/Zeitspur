import secrets
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """Jeder Test bekommt automatisch einen eigenen Datenordner, damit nie %LOCALAPPDATA%\\Zeitspur
    (config.yaml, key.bin, zeitspur.db) angefasst wird."""
    d = tmp_path / "data"
    d.mkdir(exist_ok=True)
    monkeypatch.setenv("ZEITSPUR_DATA_DIR", str(d))
    return d


@pytest.fixture(autouse=True)
def _no_native_windows_ui(monkeypatch):
    """Ob windows/ZeitspurUI gebaut ist, darf kein Testergebnis ändern: Tests sehen keine native Oberfläche.
    Wer sie braucht (tests/test_winnative.py), setzt exe_path selbst."""
    from zeitspur import winnative

    monkeypatch.setattr(winnative, "exe_path", lambda: None)


class MemoryKeychain:
    """Ersatz für den Mac-Schlüsselbund im Arbeitsspeicher (gleiche Schnittstelle wie mackeychain._SystemKeychain)."""

    def __init__(self):
        self.items: dict[tuple[str, str], bytes] = {}

    def get(self, service, account):
        return self.items.get((service, account))

    def add(self, service, account, value):
        if (service, account) in self.items:
            return False
        self.items[(service, account)] = bytes(value)
        return True

    def delete(self, service, account):
        return self.items.pop((service, account), None) is not None


@pytest.fixture(autouse=True)
def _isolated_keychain(monkeypatch, tmp_path):
    """Am Mac: Tests fassen den echten Schlüsselbund so wenig an wie den echten Datenordner. Die Aufnahmetests
    laufen wie unter Windows, als wäre die Bildschirmaufnahme freigegeben (sie liefern ihre Bilder selbst);
    was ohne Freigabe passiert, prüfen eigene Tests."""
    if sys.platform != "darwin":
        return None
    from zeitspur import macbrowsers, maccapture, macgames, mackeychain, macutil, plugins, winutil
    from zeitspur.capture import CaptureLoop

    # Eigenes Home je Test: Pfade unter ~/Library (Claude-Desktop-Konfiguration, LaunchAgents, Protokolle)
    # zeigen so nie auf die echten Dateien
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    store = MemoryKeychain()
    monkeypatch.setattr(mackeychain, "_store", store)
    monkeypatch.setattr(mackeychain, "_master_cache", None)
    monkeypatch.setattr(winutil, "screen_capture_allowed", lambda: True)
    monkeypatch.setattr(winutil, "on_battery", lambda: False)    # Akkubetrieb prüfen eigene Tests
    monkeypatch.setattr(winutil, "open_external", lambda target: pytest.fail(f"Test wollte {target} öffnen"))
    # Die plattformneutralen Aufnahmetests liefern ihre Bilder über _screenshots (einstufig); die zweistufige
    # Mac-Aufnahme prüfen eigene Tests. Den echten Bildschirm nimmt kein Test auf.
    monkeypatch.setattr(CaptureLoop, "TWO_STAGE", False)
    # Ebenso die Plugin-Logik: plattformneutrale Tests (auch der Windows-Plugins mit Attrappen) laufen mit allen
    # Plugins; das Ausblenden der Windows-Plugins am Mac prüfen eigene Tests (test_mac_plugins.py)
    monkeypatch.setattr(plugins, "WINDOWS_ONLY", frozenset())
    monkeypatch.setattr(maccapture, "_screenshot", lambda *a, **k: pytest.fail("Test wollte den Bildschirm aufnehmen"))
    monkeypatch.setattr(maccapture, "_shareable_content", lambda: pytest.fail("Test wollte Bildschirme auslesen"))
    # Kein Test fragt einen echten Browser (das löste die Rückfrage "... möchte Edge steuern" aus)
    monkeypatch.setattr(macbrowsers, "_osascript", lambda script: (False, "in Tests gesperrt"))
    monkeypatch.setattr(macutil, "_detector", None)
    # Spielerkennung: frische Zwischenspeicher, und kein Test liest den echten Prozessbaum des Testrechners
    monkeypatch.setattr(macgames, "_verdicts", {})
    monkeypatch.setattr(macgames, "_categories", {})
    monkeypatch.setattr(macgames, "_parent_pid", lambda pid: None)
    monkeypatch.setattr(macgames, "_process_path", lambda pid: None)
    # Fokusfilter: kein Test hängt am echten Fokusstand dieses Rechners (focus_notify setzt ihn)
    from zeitspur import macfocus

    fake = FakeNotify()
    monkeypatch.setattr(macfocus, "_open", lambda: fake)
    return store


class FakeNotify:
    """Ersatz für libnotify (macfocus._LibNotify): set_state spielt die Fokusfilter-Erweiterung."""

    def __init__(self):
        self.value = 0
        self.flag = False
        self.names: list[str] = []
        self.closed = 0

    def register(self, name):
        self.names.append(name)
        self.flag = True            # wie libnotify: die erste Prüfung meldet immer eine Änderung
        return len(self.names)

    def changed(self, token):
        flag, self.flag = self.flag, False
        return flag

    def state(self, token):
        return self.value

    def close(self, token):
        self.closed += 1

    def set_state(self, value):
        self.value = value
        self.flag = True


@pytest.fixture
def focus_notify():
    """Die Attrappe, über die Zeitspur in diesem Test den Fokusstand liest (nur am Mac)."""
    from zeitspur import macfocus

    return macfocus._open()


@pytest.fixture
def data_dir(_isolated_data_dir):
    """Expliziter Zugriff auf den isolierten Datenordner."""
    return _isolated_data_dir


@pytest.fixture
def key() -> bytes:
    return secrets.token_bytes(32)


@pytest.fixture
def storage(tmp_path, key):
    from zeitspur.storage import Storage

    s = Storage(tmp_path / "zeitspur.db", key)
    yield s
    s.close()
