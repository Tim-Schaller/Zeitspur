"""Kalender (macOS): EventKit-Termine -> Zeilen; Zugriff nur in der App mit Begründungstext (erfundene Daten)."""
import json
import sys

import pytest

from zeitspur import maccalendar, plugins
from zeitspur.config import Config

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="EventKit gibt es nur am Mac")

H = 3_600_000
T = 1_790_000_000_000


class _Date:
    def __init__(self, ms):
        self.ms = ms

    def timeIntervalSince1970(self):
        return self.ms / 1000


class _Url:
    def __init__(self, spec):
        self.spec = spec

    def resourceSpecifier(self):
        return self.spec


class _Person:
    def __init__(self, name=None, mail=None, me=False, status=2, kind=1):
        self._name, self._mail, self._me, self._status, self._kind = name, mail, me, status, kind

    def name(self):
        return self._name

    def URL(self):
        return _Url(self._mail) if self._mail else None

    def isCurrentUser(self):
        return self._me

    def participantStatus(self):
        return self._status

    def participantType(self):
        return self._kind


class _Calendar:
    def __init__(self, title, kind=0):
        self._title, self._kind = title, kind

    def title(self):
        return self._title

    def type(self):
        return self._kind


class _Event:
    def __init__(self, title, start, end, calendar, *, attendees=(), organizer=None, location=None, all_day=False,
                 status=1, ident="uid-1"):
        self._v = dict(title=title, start=start, end=end, calendar=calendar, attendees=list(attendees),
                       organizer=organizer, location=location, all_day=all_day, status=status, ident=ident)

    def title(self): return self._v["title"]
    def startDate(self): return _Date(self._v["start"])
    def endDate(self): return _Date(self._v["end"])
    def calendar(self): return self._v["calendar"]
    def attendees(self): return self._v["attendees"]
    def organizer(self): return self._v["organizer"]
    def location(self): return self._v["location"]
    def isAllDay(self): return self._v["all_day"]
    def status(self): return self._v["status"]
    def calendarItemExternalIdentifier(self): return self._v["ident"]
    def eventIdentifier(self): return None


def _fake_store(monkeypatch, events):
    class Store:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

        def predicateForEventsWithStartDate_endDate_calendars_(self, start, end, calendars):
            return (start, end)

        def eventsMatchingPredicate_(self, predicate):
            return events

    monkeypatch.setattr(maccalendar, "_eventkit", lambda: {"EKEventStore": Store})


def test_termine_werden_zu_zeilen(monkeypatch):
    work = _Calendar("Arbeit")
    _fake_store(monkeypatch, [
        _Event("Projektbesprechung", T, T + H, work, location="Raum 1", ident="a",
               organizer=_Person("Max Mustermann"),
               attendees=[_Person("Max Mustermann"), _Person(mail="erika@example.com"), _Person("Ich", me=True),
                          _Person("Raum 1", kind=maccalendar.PARTICIPANT_ROOM)]),
        _Event("Zahnarzt", T + 3 * H, T + 4 * H, _Calendar("Privat"), ident="b"),
        _Event("Urlaub", T, T + 48 * H, work, all_day=True, ident="c"),
        _Event("Abgesagt", T, T + H, work, status=maccalendar.STATUS_CANCELED, ident="d"),
        _Event("Abgelehnt", T, T + H, work, attendees=[_Person("Ich", me=True, status=3), _Person("Max")], ident="e"),
        _Event("Max hat Geburtstag", T, T + 24 * H, _Calendar("Geburtstage", kind=4), all_day=True, ident="f"),
        _Event("Neujahr", T, T + 24 * H, _Calendar("Feiertage in Deutschland"), all_day=True, ident="g"),
        _Event(None, T, T + H, work, ident="h"),
    ])
    rows = maccalendar.read_events(T - H, T + 72 * H, ["feiertage in deutschland"])
    by = {r["ext_id"].split("|")[0]: r for r in rows}
    assert sorted(by) == ["a", "b", "c", "d", "h"]                  # ohne Abgelehntes, Geburtstage, Feiertage
    meeting = by["a"]
    assert meeting["subject"] == "Projektbesprechung" and meeting["category"] == "meeting"
    assert meeting["attendees"] == "Max Mustermann; erika@example.com"   # ohne mich selbst und ohne den Raum
    assert meeting["organizer"] == "Max Mustermann" and meeting["location"] == "Raum 1"
    assert json.loads(meeting["extra"]) == {"calendar": "Arbeit", "all_day": False}
    assert by["b"]["category"] == "appointment" and by["b"]["attendees"] is None
    assert by["c"]["ts_end"] == T + 48 * H - 1 and json.loads(by["c"]["extra"])["all_day"] is True
    assert json.loads(by["d"]["extra"])["canceled"] is True
    assert by["h"]["subject"] == "(ohne Titel)"
    assert meeting["ext_id"] == f"a|{T}"


def test_ohne_begruendungstext_kein_zugriff_und_kein_eventkit(monkeypatch):
    """Die Entwicklungs-Instanz (Python ohne Info.plist) würde macOS beim ersten Kalender-Zugriff beenden."""
    monkeypatch.setattr(maccalendar, "_has_usage_description", lambda: False)
    monkeypatch.setattr(maccalendar, "_eventkit", lambda: pytest.fail("EventKit darf nicht geladen werden"))
    assert maccalendar.status() is None
    assert "installierte Zeitspur-App" in maccalendar.access_reason()
    assert maccalendar.ensure_access() is False
    info = plugins.get("mac_calendar").describe(Config(installed_plugins=["mac_calendar"]))
    assert info["available"] is False and "installierte" in info["problem"]


@pytest.mark.parametrize("state, text", [
    (maccalendar.DENIED, "Datenschutz & Sicherheit › Kalender"),
    (maccalendar.WRITE_ONLY, "Datenschutz & Sicherheit › Kalender"),
    (maccalendar.RESTRICTED, "gesperrt"),
    (maccalendar.NOT_DETERMINED, None),
    (maccalendar.FULL_ACCESS, None),
])
def test_zugriffsstatus(monkeypatch, state, text):
    monkeypatch.setattr(maccalendar, "status", lambda: state)
    reason = maccalendar.access_reason()
    assert (reason is None) if text is None else (text in reason)


def test_erste_abfrage_fragt_nach_dem_zugriff(monkeypatch):
    asked = []

    class Store:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

        def requestFullAccessToEventsWithCompletion_(self, done):
            asked.append(True)
            done(True, None)

    monkeypatch.setattr(maccalendar, "status", lambda: maccalendar.NOT_DETERMINED)
    monkeypatch.setattr(maccalendar, "_eventkit", lambda: {"EKEventStore": Store})
    assert maccalendar.ensure_access(timeout_s=1) is True and asked == [True]
    monkeypatch.setattr(maccalendar, "status", lambda: maccalendar.DENIED)
    assert maccalendar.ensure_access(timeout_s=1) is False and asked == [True]   # abgelehnt: nie wieder fragen


def test_app_paket_hat_begruendung_und_berechtigung():
    """Ohne beides beendet macOS (Info.plist) bzw. die Hardened Runtime (Entitlement) den Kalender-Zugriff."""
    import plistlib
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert maccalendar.USAGE_KEY in (root / "zeitspur-mac.spec").read_text(encoding="utf-8")
    ent = plistlib.loads((root / "mac" / "Zeitspur.entitlements").read_bytes())
    assert ent.get("com.apple.security.personal-information.calendars") is True
