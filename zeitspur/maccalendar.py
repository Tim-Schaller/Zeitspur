"""Kalender am Mac: Termine aus der Kalender-App von macOS (EventKit) - iCloud, Google, Exchange, CalDAV und alle
anderen Konten, die unter Systemeinstellungen › Internetaccounts eingerichtet sind. Gegenstück zu outlook.py.

EventKit wird über PyObjC direkt geladen (objc.loadBundle), ohne eigenes Framework-Paket. Die einzige Methode mit
Rückruf (Zugriff erfragen) bekommt ihre Signatur von Hand.

Zugriff: macOS fragt einmal "Zeitspur möchte auf Ihre Kalender zugreifen". Das darf nur ein Programm, dessen
Info.plist einen Begründungstext hat (NSCalendarsFullAccessUsageDescription) - ein Zugriff ohne ihn beendet den
Prozess sofort. Deshalb liest nur die installierte App den Kalender; die Entwicklungs-Instanz aus dem Quelltext
(nacktes Python ohne Info.plist) meldet das Plugin als nicht verfügbar und lädt EventKit gar nicht erst.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any

log = logging.getLogger(__name__)

SOURCE = "mac_calendar"
USAGE_KEY = "NSCalendarsFullAccessUsageDescription"
EVENT_ENTITY = 0                                   # EKEntityTypeEvent
NOT_DETERMINED, RESTRICTED, DENIED, FULL_ACCESS, WRITE_ONLY = 0, 1, 2, 3, 4   # EKAuthorizationStatus
STATUS_CANCELED = 3                                # EKEventStatusCanceled
PARTICIPANT_DECLINED = 3                           # EKParticipantStatusDeclined
PARTICIPANT_ROOM, PARTICIPANT_RESOURCE = 3, 2      # EKParticipantType
CALENDAR_BIRTHDAY = 4                              # EKCalendarTypeBirthday
MAX_ATTENDEES = 50
REQUEST_TIMEOUT_S = 300                            # so lange wartet der Abgleich auf die Antwort in der Rückfrage
SETTINGS_HINT = "Systemeinstellungen › Datenschutz & Sicherheit › Kalender: Zeitspur einschalten."

_lock = threading.Lock()
_ek: dict[str, Any] | None = None


class CalendarAccessError(Exception):
    pass


def _has_usage_description() -> bool:
    try:
        from Foundation import NSBundle
    except ImportError:
        return False
    return bool(NSBundle.mainBundle().objectForInfoDictionaryKey_(USAGE_KEY))


def _eventkit() -> dict[str, Any]:
    global _ek
    with _lock:
        if _ek is None:
            import objc
            ns: dict[str, Any] = {}
            objc.loadBundle("EventKit", ns, bundle_path="/System/Library/Frameworks/EventKit.framework",
                            scan_classes=True)
            # void (^)(BOOL granted, NSError *error)
            objc.registerMetaDataForSelector(
                b"EKEventStore", b"requestFullAccessToEventsWithCompletion:",
                {"arguments": {2: {"callable": {"retval": {"type": b"v"},
                                                "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"},
                                                              2: {"type": b"@"}}}}}})
            _ek = ns
        return _ek


def status() -> int | None:
    """EKAuthorizationStatus - oder None, wenn dieses Programm den Kalender gar nicht fragen darf."""
    if not _has_usage_description():
        return None
    return int(_eventkit()["EKEventStore"].authorizationStatusForEntityType_(EVENT_ENTITY))


def access_reason() -> str | None:
    """Warum der Kalender gerade nicht lesbar ist - None, wenn er es ist oder die Rückfrage noch aussteht."""
    s = status()
    if s is None:
        return "Den Kalender kann nur die installierte Zeitspur-App lesen."
    if s in (DENIED, WRITE_ONLY):
        return "Kein Zugriff auf den Kalender. " + SETTINGS_HINT
    if s == RESTRICTED:
        return "Der Zugriff auf den Kalender ist auf diesem Mac gesperrt (Bildschirmzeit oder Verwaltung)."
    return None


def ensure_access(timeout_s: float = REQUEST_TIMEOUT_S) -> bool:
    """Fragt beim ersten Mal nach dem Zugriff (Rückfrage von macOS) und wartet auf die Antwort."""
    s = status()
    if s == FULL_ACCESS:
        return True
    if s != NOT_DETERMINED:
        return False
    done = threading.Event()
    result = {"granted": False}

    def answered(granted, error):
        result["granted"] = bool(granted)
        if error is not None:
            log.info("Kalender-Zugriff: %s", error)
        done.set()

    store = _eventkit()["EKEventStore"].alloc().init()
    store.requestFullAccessToEventsWithCompletion_(answered)
    if not done.wait(timeout_s):
        raise CalendarAccessError("Die Rückfrage zum Kalender-Zugriff ist noch offen.")
    return result["granted"]


def _person(participant) -> str | None:
    if participant is None:
        return None
    name = participant.name()
    if name:
        return str(name).strip() or None
    url = participant.URL()
    spec = url.resourceSpecifier() if url is not None else None
    return str(spec).strip() or None if spec else None


def build_row(*, ident: str, title: str | None, start_ms: int, end_ms: int, all_day: bool, location: str | None,
              organizer: str | None, attendees: list[str], calendar: str, canceled: bool) -> dict:
    """Ein Termin als Zeile für calendar_events (wie ics_calendar)."""
    if all_day:
        end_ms -= 1            # bis Ende des letzten Tages, nicht bis 0:00 des Folgetags
    extra: dict[str, Any] = {"calendar": calendar, "all_day": all_day}
    if canceled:
        extra["canceled"] = True
    people = [a for a in attendees if a][:MAX_ATTENDEES]
    return {
        "ext_id": f"{ident}|{start_ms}", "ts_start": start_ms, "ts_end": max(end_ms, start_ms),
        "subject": (title or "").strip() or "(ohne Titel)",
        "location": (location or "").strip() or None,
        "organizer": organizer,
        "attendees": "; ".join(people) or None,
        "category": "meeting" if people else "appointment",
        "extra": json.dumps(extra, ensure_ascii=False),
    }


def _ms(nsdate) -> int:
    return int(round(nsdate.timeIntervalSince1970() * 1000))


def read_events(start_ms: int, end_ms: int, ignore_calendars: list[str]) -> list[dict]:
    """Termine im Zeitraum. Ausgelassen: Geburtstage, abgelehnte Einladungen, Kalender aus ignore_calendars."""
    from Foundation import NSDate

    ignored = {c.strip().casefold() for c in ignore_calendars if c.strip()}
    store = _eventkit()["EKEventStore"].alloc().init()
    predicate = store.predicateForEventsWithStartDate_endDate_calendars_(
        NSDate.dateWithTimeIntervalSince1970_(start_ms / 1000), NSDate.dateWithTimeIntervalSince1970_(end_ms / 1000),
        None)
    rows: list[dict] = []
    for ev in store.eventsMatchingPredicate_(predicate) or []:
        cal = ev.calendar()
        cal_title = str(cal.title() or "") if cal is not None else ""
        if (cal is not None and int(cal.type()) == CALENDAR_BIRTHDAY) or cal_title.casefold() in ignored:
            continue
        attendees: list[str] = []
        declined = False
        for p in ev.attendees() or []:
            if p.isCurrentUser():
                declined = int(p.participantStatus()) == PARTICIPANT_DECLINED
                continue
            if int(p.participantType()) in (PARTICIPANT_ROOM, PARTICIPANT_RESOURCE):
                continue
            attendees.append(_person(p) or "")
        if declined:
            continue
        ident = str(ev.calendarItemExternalIdentifier() or ev.eventIdentifier() or "")
        rows.append(build_row(
            ident=ident or f"{cal_title}-{_ms(ev.startDate())}", title=ev.title(), start_ms=_ms(ev.startDate()),
            end_ms=_ms(ev.endDate()), all_day=bool(ev.isAllDay()), location=ev.location(),
            organizer=_person(ev.organizer()), attendees=attendees, calendar=cal_title,
            canceled=int(ev.status()) == STATUS_CANCELED))
    return rows


def calendar_names() -> list[str]:
    """Namen der Kalender (für den Verbindungstest)."""
    store = _eventkit()["EKEventStore"].alloc().init()
    return sorted({str(c.title()) for c in store.calendarsForEntityType_(EVENT_ENTITY) or [] if c.title()})
