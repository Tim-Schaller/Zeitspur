"""Fokus-Sitzungen unter Windows (zeitspur/winfocus.py) - mit einem erfundenen FocusSessionManager."""
from __future__ import annotations

import pytest

from zeitspur import winfocus


class FakeManager:
    def __init__(self, active=False):
        self.is_focus_active = active
        self.handlers = {}

    def add_is_focus_active_changed(self, handler):
        token = len(self.handlers) + 1
        self.handlers[token] = handler
        return token

    def remove_is_focus_active_changed(self, token):
        del self.handlers[token]

    def switch(self, active):
        self.is_focus_active = active
        for h in list(self.handlers.values()):
            h(self, None)


def test_waechter_folgt_den_ereignissen():
    m = FakeManager(active=False)
    w = winfocus.FocusWatcher(lambda: m)
    assert w.poll() is False
    m.switch(True)
    assert w.poll() is True
    w.close()
    assert m.handlers == {}


def test_ohne_schnittstelle_unbekannt():
    def kaputt():
        raise ImportError("winrt fehlt")

    assert winfocus.FocusWatcher(kaputt).poll() is None
    assert winfocus.FocusWatcher(lambda: None).poll() is None


@pytest.mark.parametrize("active, pause, only, reason", [
    (None, True, True, ""),                                 # unbekannt hält nie an
    (True, True, False, winfocus.REASON_PAUSE),
    (False, True, False, ""),
    (False, False, True, winfocus.REASON_NOT_ALLOWED),
    (True, False, True, ""),
    (True, False, False, ""),
])
def test_pause_reason(active, pause, only, reason):
    assert winfocus.pause_reason(active, pause, only) == reason
