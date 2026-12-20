"""Plugins am Mac: Gegenstücke der Windows-Plugins, die Windows-Schnittstellen brauchen.

Ein Gegenstück übernimmt die Id des Windows-Plugins (etwa "pc_times"). Seine Ereignisse landen damit in derselben
Quelle und Zeitstrahl-Zeile, und alles, was eine Quelle beim Namen kennt (Standort-Spur, WLAN-Ortsnamen, Claude),
funktioniert ohne Sonderweg. plugins._registry() tauscht die Windows-Plugins nur am Mac gegen diese Klassen aus;
unter Windows wird dieses Modul nie geladen.
"""
from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from .plugins import (BrowserHistoryPlugin, CallsLocalPlugin, EventPlugin, Field, SyncContext,
                      NotificationsPlugin, TeamsLocalPlugin, WifiPlugin, WindowsLocationPlugin)

if TYPE_CHECKING:  # pragma: no cover
    from .config import Config
    from .storage import Storage


class MacTimesPlugin(EventPlugin):
    id = "pc_times"
    name = "Mac-Zeiten"
    summary = "Wann der Mac an war: Einschalten, Aufklappen, Ruhezustand, Herunterfahren."
    description = ("Liest aus dem Energie-Protokoll von macOS, wann der Mac eingeschaltet, aufgeklappt oder "
                   "aufgeweckt, zugeklappt, schlafen gelegt und heruntergefahren wurde – auch rückwirkend und auch "
                   "für Zeiten, in denen Zeitspur nicht lief. Geht nur der Bildschirm aus (etwa am externen "
                   "Monitor), zählt das ebenfalls als Pause. Ohne Adminrechte, ohne Netz.")
    category = "PC & Netzwerk"
    icon = "💻"
    lane = "PC"
    label = "PC"
    color = "#868e96"
    records = "Beginn und Ende der Zeiten, in denen der Mac an war (Bildschirm an, kein Ruhezustand), mit Grund."
    setup_steps = ("Plugin hinzufügen – fertig. macOS hebt das Energie-Protokoll etwa eine Woche lang auf.",)
    mac = True

    def __init__(self) -> None:
        self._times = None

    def _reader(self):
        if self._times is None:
            from .mactimes import MacTimes
            self._times = MacTimes()
        return self._times

    def expected_errors(self) -> tuple[type[Exception], ...]:
        from .mactimes import MacTimesError
        from .plugins import PluginError
        return (PluginError, MacTimesError)

    def unavailable_reason(self) -> str | None:
        from .mactimes import access_reason
        return access_reason()

    def test_connection(self, cfg: "Config") -> str:
        from datetime import datetime

        from . import timeutil
        reason = self.unavailable_reason()
        if reason:
            return reason
        now = timeutil.now_ms()
        rows = self._reader().fetch(now - 86_400_000, now)
        if not rows:
            return "Bereit. In den letzten 24 Stunden war der Mac laut Energie-Protokoll nicht an."
        last = rows[-1]
        since = datetime.fromtimestamp(last["ts_start"] / 1000).strftime("%d.%m. %H:%M")
        return f"Bereit. Zuletzt: {last['subject']}, ab {since}."

    def fetch(self, ctx: SyncContext, start: date, end: date) -> list[dict]:
        return self._reader().fetch(ctx.window_start, ctx.window_end)


class MacCalendarPlugin(EventPlugin):
    id = "mac_calendar"
    name = "Kalender (macOS)"
    summary = "Termine aus der Kalender-App: iCloud, Google, Exchange … – ohne Anmeldung in Zeitspur."
    description = ("Termine aus der Kalender-App von macOS als Marker im Zeitstrahl – aus allen Konten, die unter "
                   "Systemeinstellungen › Internetaccounts eingerichtet sind (iCloud, Google, Microsoft Exchange, "
                   "CalDAV …). Serientermine sind schon aufgelöst. Einladungen, die Sie abgelehnt haben, und "
                   "Geburtstage erscheinen nicht. Das neue Outlook für Mac teilt seine Termine nicht mit macOS – "
                   "dafür das Exchange-Konto auch in den Internetaccounts anlegen oder „Kalender per ICS-Link“ nutzen.")
    category = "Kalender & Mail"
    icon = "📅"
    lane = "Termine"
    label = "Kalender"
    color = "#1971c2"
    records = "Betreff, Beginn und Ende, Ort, Organisator und Teilnehmer Ihrer Termine (±14 Tage), dazu der Kalender."
    setup_steps = ("Plugin hinzufügen – macOS fragt einmal, ob Zeitspur auf Ihre Kalender zugreifen darf.",
                   "Kalender, die nicht erscheinen sollen (etwa Feiertage), unten unter „Auslassen“ eintragen.")
    setting_fields = (
        Field("ignore_calendars", "Kalender auslassen (Namen, je Zeile)", kind="list", default=[], optional=True,
              help="Name wie in der Kalender-App, z. B. Feiertage in Deutschland."),
    )
    mac = True

    def expected_errors(self) -> tuple[type[Exception], ...]:
        from .maccalendar import CalendarAccessError
        from .plugins import PluginError
        return (PluginError, CalendarAccessError)

    def unavailable_reason(self) -> str | None:
        from .maccalendar import access_reason
        return access_reason()

    def test_connection(self, cfg: "Config") -> str:
        from . import maccalendar
        reason = maccalendar.access_reason()
        if reason:
            return reason
        if not maccalendar.ensure_access():
            return "Kein Zugriff auf den Kalender. " + maccalendar.SETTINGS_HINT
        names = maccalendar.calendar_names()
        if not names:
            return "Bereit, aber in der Kalender-App ist kein Kalender eingerichtet."
        return f"Bereit. {len(names)} Kalender: " + ", ".join(names[:8]) + (" …" if len(names) > 8 else "")

    def fetch(self, ctx: SyncContext, start: date, end: date) -> list[dict]:
        from . import maccalendar
        from .plugins import PluginError
        if not maccalendar.ensure_access():
            raise PluginError("Kein Zugriff auf den Kalender. " + maccalendar.SETTINGS_HINT)
        return maccalendar.read_events(ctx.window_start, ctx.window_end,
                                       self.settings(ctx.cfg).get("ignore_calendars") or [])


class MacBrowserHistoryPlugin(BrowserHistoryPlugin):
    """Wie unter Windows (Einstellungen, Surf-Phasen), nur andere Ordner - und Safari."""
    summary = "Besuchte Websites aus Safari, Edge, Chrome, Firefox … – zusammengefasst je Surf-Phase."
    description = ("Liest den Verlauf von Safari, Edge, Chrome, Brave, Vivaldi, Arc, Opera und Firefox – nur lesend. "
                   "Statt jedes einzelnen Aufrufs erscheinen Surf-Phasen mit den meistbesuchten Websites; die "
                   "Seitentitel stehen Claude zur Verfügung. Private Fenster landen gar nicht erst im Verlauf, "
                   "Besuche auf iPhone und iPad (über iCloud in Safari) werden übersprungen. macOS gibt die Verläufe "
                   "nur mit Festplattenvollzugriff für Zeitspur frei.")
    setup_steps = ("Plugin hinzufügen – alle gefundenen Browser-Profile werden gelesen.",
                   "Systemeinstellungen › Datenschutz & Sicherheit › Festplattenvollzugriff › Zeitspur einschalten – "
                   "macOS schützt die Verläufe aller Browser.",
                   "Domains, die nie erscheinen sollen, unten eintragen (z. B. meine-bank.de).")
    mac = True

    BLOCKED_RETRY_MS = 30 * 60_000      # so lange gilt eine Sperre durch macOS, dann versucht der Abgleich es neu

    def expected_errors(self) -> tuple[type[Exception], ...]:
        from .macbrowserhistory import BrowsersBlocked
        from .plugins import PluginError
        return (PluginError, BrowsersBlocked)

    def __init__(self) -> None:
        self._blocked: tuple[int, str] | None = None

    def unavailable_reason(self) -> str | None:
        # Nur nachsehen, ob es Browser gibt - hineinsehen würde ohne Festplattenvollzugriff eine Rückfrage auslösen,
        # und das hier läuft schon beim Öffnen des Plugin-Fensters.
        from .macbrowserhistory import installed_browsers
        return None if installed_browsers() else "Kein unterstützter Browser gefunden."

    def not_ready_reason(self, cfg: "Config") -> str | None:
        from . import timeutil
        if self._blocked and timeutil.now_ms() - self._blocked[0] < self.BLOCKED_RETRY_MS:
            return self._blocked[1]
        return super().not_ready_reason(cfg)

    def test_connection(self, cfg: "Config") -> str:
        from .macbrowserhistory import describe_profiles
        return describe_profiles()

    def fetch(self, ctx: SyncContext, start: date, end: date) -> list[dict]:
        from . import timeutil
        from .macbrowserhistory import BrowsersBlocked, fetch_phases
        s = self.settings(ctx.cfg)
        try:
            rows = fetch_phases(ctx.window_start, ctx.window_end, exclude_domains=s.get("exclude_domains") or [],
                                store_titles=bool(s.get("store_titles")), title_patterns=ctx.cfg.title_patterns())
        except BrowsersBlocked as e:
            self._blocked = (timeutil.now_ms(), str(e))
            raise
        self._blocked = None
        return rows


class MacCallsPlugin(CallsLocalPlugin):
    """Wie unter Windows (Einstellungen, Zeilen), Quelle sind die Audio-Prozesse von macOS."""
    summary = "Zoom, FaceTime, Slack, Webex, WhatsApp, Meetings im Browser … – erkannt am Mikrofon."
    description = ("Erkennt Gespräche und Meetings in jeder App daran, dass sie das Mikrofon benutzt – Zoom, "
                   "FaceTime, Telefonate über das iPhone, Slack-Huddles, Webex, Discord, WhatsApp, Signal und "
                   "Meetings im Browser (Google Meet, Teams im Web …). Läuft dabei eine Kamera, gilt es als "
                   "Videogespräch. Dieselbe Angabe, aus der macOS den orangen Mikrofon-Punkt zeigt – Zeitspur nimmt "
                   "nichts auf und braucht keine Mikrofon-Freigabe. Erfasst ab dem Hinzufügen. Teams-Gespräche "
                   "übernimmt das Plugin „Teams-Gespräche (lokal)“, wenn es installiert ist.")
    setting_fields = (
        Field("ignore_apps", "Auslassen (App-Namen, je Zeile)", kind="list", default=[], optional=True,
              help="Name wie im Zeitstrahl, z. B. Sprachmemos."),
        CallsLocalPlugin.setting_fields[1],
    )
    mac = True

    def _rec(self):
        if self._recorder is None:
            from .maccalls import CallsRecorder
            self._recorder = CallsRecorder()
        return self._recorder

    def unavailable_reason(self) -> str | None:
        from .maccalls import access_reason
        return access_reason()

    def test_connection(self, cfg: "Config") -> str:
        from .maccalls import describe_recent
        return self.unavailable_reason() or describe_recent()


class MacTeamsLocalPlugin(TeamsLocalPlugin):
    """Wie unter Windows: Teams am Mikrofon, Gegenüber aus dem Fenstertitel - Quelle wie MacCallsPlugin."""
    summary = "Teams-Anrufe und -Meetings an diesem Mac – erkannt am Mikrofon, ohne Konto."
    description = ("Erkennt Teams-Anrufe und -Besprechungen daran, dass Teams auf diesem Mac das Mikrofon "
                   "benutzt – ohne Entra-App, ohne Zugangsdaten, ohne Netz. Nur Gespräche an diesem Mac: Was am "
                   "Handy oder Tischtelefon läuft, erscheint nicht; das kennt nur das Plugin „Microsoft Teams“. "
                   "Zeiten genau, Gesprächspartner nur, wenn Teams sie im Fenstertitel zeigt. Erfasst ab dem "
                   "Hinzufügen.")
    setup_steps = ("Plugin hinzufügen – ab dann wird jedes Teams-Gespräch an diesem Mac erfasst.",)
    mac = True

    def _rec(self):
        if self._recorder is None:
            from . import timeutil
            from .maccalls import TRACKER, window_titles
            from .teams_local import CallRecorder
            self._recorder = CallRecorder(read_usage=lambda: TRACKER.usages(timeutil.now_ms(), "Microsoft Teams"),
                                          read_titles=lambda: window_titles("Microsoft Teams"))
        return self._recorder

    def unavailable_reason(self) -> str | None:
        from .maccalls import access_reason
        return access_reason()

    def test_connection(self, cfg: "Config") -> str:
        from . import timeutil
        from .maccalls import TRACKER
        reason = self.unavailable_reason()
        if reason:
            return reason
        if any(u.running for u in TRACKER.usages(timeutil.now_ms(), "Microsoft Teams")):
            return "Bereit. Teams benutzt gerade das Mikrofon – das laufende Gespräch wird erfasst."
        return "Bereit. Das nächste Teams-Gespräch an diesem Mac wird erfasst."


class MacWifiPlugin(WifiPlugin):
    """Wie unter Windows (Zeilen, Ortszuordnung), aber mitgeschrieben statt aus einem Protokoll gelesen."""
    summary = "Mit welchem WLAN der Mac wann verbunden war – als Ortshinweis ohne GPS."
    description = ("Schreibt mit, mit welchem Funknetz der Mac wann verbunden ist – ab dem Hinzufügen, solange "
                   "Zeitspur läuft (macOS führt darüber kein lesbares Protokoll). Ordnen Sie Netznamen Orte zu "
                   "(„Firma-WLAN = Büro“), wird daraus ein Ortshinweis ohne GPS, den auch Claude nutzt. "
                   "Kabelverbindungen erscheinen nicht. macOS gibt den Netznamen nur mit Ortungsfreigabe heraus.")
    setup_steps = ("Plugin hinzufügen – macOS fragt einmal, ob Zeitspur Ihren Standort verwenden darf (nur so "
                   "bekommt es den Netznamen).",
                   "Optional unten Orte zuordnen, je Zeile „Netzname = Ort“, z. B. „Firma-WLAN = Büro“.")
    observes = True
    mac = True

    def __init__(self) -> None:
        self._recorder = None

    def unavailable_reason(self) -> str | None:
        from .macwifi import has_interface
        from .maclocation import access_reason
        if not has_interface():
            return "Dieser Mac hat kein WLAN."
        return access_reason()

    def test_connection(self, cfg: "Config") -> str:
        from .maclocation import SERVICE
        from .macwifi import read_ssid
        reason = self.unavailable_reason()
        if reason:
            return reason
        SERVICE.request_authorization()
        ssid = read_ssid()
        return f"Bereit. Verbunden mit „{ssid}“." if ssid else "Bereit, aber gerade mit keinem WLAN verbunden."

    def observe(self, cfg: "Config", storage: "Storage", now_ms: int, *, titles_allowed: bool = True) -> int:
        from .macwifi import WifiRecorder
        from .maclocation import SERVICE
        from .wifi import parse_places
        if self._recorder is None:
            SERVICE.request_authorization()          # einmal: die Rückfrage von macOS
            self._recorder = WifiRecorder()
        return self._recorder.observe(storage, now_ms, parse_places(self.settings(cfg).get("places") or []))

    def on_remove(self, storage: "Storage") -> None:
        self._recorder = None


class MacLocationPlugin(WindowsLocationPlugin):
    """Wie unter Windows (Messabstand, Aufenthalte, Standort-Spur), Quelle ist die Ortung von macOS."""
    name = "Mac-Standort"
    summary = "Wo dieser Mac ist – über die Ortung von macOS, ohne Handy."
    description = ("Fragt die Ortung von macOS, wo dieser Mac gerade ist – solange er an ist und die Aufnahme "
                   "läuft. macOS bestimmt den Standort über die WLAN-Netze in der Umgebung. Daraus entstehen "
                   "Aufenthalte für die Standort-Spur, auch ohne Handy und ohne zugeordnete WLAN-Namen. Unterwegs im "
                   "Auto weiß es naturgemäß nichts – Fahrten kennt nur Dawarich.")
    privacy = ("Bewegungsdaten sind besonders schutzwürdig – sie bleiben verschlüsselt auf diesem Mac. macOS selbst "
               "bestimmt den Standort über den Ortungsdienst von Apple (anhand der WLAN-Netze in der Umgebung).")
    setup_steps = ("Plugin hinzufügen – macOS fragt einmal, ob Zeitspur Ihren Standort verwenden darf.",
                   "Später ändern: Systemeinstellungen › Datenschutz & Sicherheit › Ortungsdienste › Zeitspur.")
    mac = True

    def _rec(self):
        with self._lock:
            if self._recorder is None:
                from .maclocation import Sampler
                from .windows_location import LocationRecorder
                self._recorder = LocationRecorder(sampler=Sampler())
            return self._recorder

    def unavailable_reason(self) -> str | None:
        from .maclocation import access_reason
        return access_reason()

    def test_connection(self, cfg: "Config") -> str:
        from .maclocation import access_reason, describe_fix
        reason = access_reason()
        if reason:
            return reason
        return describe_fix(self._rec().sampler.wait_for_fix())


class MacNotificationsPlugin(NotificationsPlugin):
    """Wie unter Windows (Einstellungen, Zeilen), Quelle ist die Mitteilungszentrale von macOS."""
    name = "Mitteilungen (macOS)"
    description = ("Schreibt die Mitteilungen mit, die macOS anzeigt – von Teams, Outlook, Slack, WhatsApp, "
                   "Nachrichten, Mail und jeder anderen App: Absender bzw. Titel und, wenn gewünscht, die "
                   "Textvorschau. macOS behält Mitteilungen nur eine Weile, deshalb wird ab dem Hinzufügen laufend "
                   "mitgeschrieben. Während die Aufnahme pausiert, wird nichts gelesen. macOS gibt die Mitteilungen "
                   "nur mit Festplattenvollzugriff für Zeitspur frei.")
    setup_steps = ("Systemeinstellungen › Datenschutz & Sicherheit › Festplattenvollzugriff › Zeitspur einschalten.",
                   "Plugin hinzufügen – ab dann wird jede neue Mitteilung erfasst.",
                   "Unten festlegen, ob die Textvorschau gespeichert wird und welche Apps außen vor bleiben.")
    setting_fields = (
        NotificationsPlugin.setting_fields[0],
        Field("ignore_system", "Systemmeldungen von macOS auslassen", kind="bool", default=True, optional=True),
        *NotificationsPlugin.setting_fields[2:],
    )
    mac = True

    def _rec(self):
        if self._recorder is None:
            from .macnotifications import NotificationRecorder
            self._recorder = NotificationRecorder()
        return self._recorder

    def unavailable_reason(self) -> str | None:
        return None   # die Datenbank hier nicht anfassen: das läuft schon beim Öffnen des Plugin-Fensters

    def not_ready_reason(self, cfg: "Config") -> str | None:
        # Was der Mitschreiber zuletzt erlebt hat. Als "Problem" sichtbar, hält aber den Beobachter nicht an: Er
        # versucht es weiter und liest, sobald der Festplattenvollzugriff erteilt ist.
        if self._recorder is not None and self._recorder.blocked:
            return "Mitteilungen nicht lesbar: " + self._recorder.blocked
        return None

    def test_connection(self, cfg: "Config") -> str:
        from .macnotifications import describe_current
        return describe_current()


class MacMailPlugin(EventPlugin):
    id = "mac_mail"
    name = "Apple Mail"
    summary = "Gesendete und empfangene Mails aus Apple Mail: Betreff, Absender, Zeit – kein Inhalt."
    description = ("Zeigt, wann Sie welche Mails geschrieben und bekommen haben – aus Apple Mail, für alle dort "
                   "eingerichteten Konten (iCloud, Google, Exchange, IMAP …). Gespeichert werden Betreff, Absender "
                   "bzw. Empfänger und Uhrzeit aus dem Posteingang und den gesendeten Mails, nie der Mailtext oder "
                   "Anhänge. macOS gibt die Mails nur mit Festplattenvollzugriff für Zeitspur frei.")
    category = "Kalender & Mail"
    icon = "✉️"
    lane = "Mails"
    label = "Mail"
    color = "#4c6ef5"
    records = "Betreff, Absender bzw. Empfänger und Zeitpunkt von Mails aus dem Posteingang und den gesendeten Mails."
    privacy = "Betreffzeilen und Namen Ihrer Korrespondenz landen (verschlüsselt) in der Datenbank – keine Mailtexte."
    setup_steps = ("Systemeinstellungen › Datenschutz & Sicherheit › Festplattenvollzugriff › Zeitspur einschalten.",
                   "Plugin hinzufügen; unten wählen, ob gesendete, empfangene oder beide Mails erscheinen.")
    setting_fields = (
        Field("sent", "Gesendete Mails", kind="bool", default=True, optional=True),
        Field("received", "Empfangene Mails (Posteingang)", kind="bool", default=True, optional=True),
    )
    mac = True
    BLOCKED_RETRY_MS = 30 * 60_000

    def __init__(self) -> None:
        self._blocked: tuple[int, str] | None = None

    def expected_errors(self) -> tuple[type[Exception], ...]:
        from .macmail import MailBlocked
        from .plugins import PluginError
        return (PluginError, MailBlocked)

    def unavailable_reason(self) -> str | None:
        from .macmail import mail_dir
        return None if mail_dir().exists() else "Apple Mail ist auf diesem Mac nicht eingerichtet."

    def not_ready_reason(self, cfg: "Config") -> str | None:
        from . import timeutil
        s = self.settings(cfg)
        if not s.get("sent") and not s.get("received"):
            return "weder gesendete noch empfangene Mails ausgewählt"
        if self._blocked and timeutil.now_ms() - self._blocked[0] < self.BLOCKED_RETRY_MS:
            return "Apple Mail nicht lesbar: " + self._blocked[1]
        return None

    def test_connection(self, cfg: "Config") -> str:
        from .macmail import describe
        return describe()

    def fetch(self, ctx: SyncContext, start: date, end: date) -> list[dict]:
        from . import macmail, timeutil
        s = self.settings(ctx.cfg)
        try:
            rows = macmail.fetch(ctx.window_start, ctx.window_end, sent=bool(s.get("sent")),
                                 received=bool(s.get("received")))
        except macmail.MailBlocked as e:
            self._blocked = (timeutil.now_ms(), str(e))
            raise
        self._blocked = None
        return rows


class MacOutlookMailPlugin(EventPlugin):
    """Outlook-Mails über Microsoft 365 (graph_mail): eigene Anmeldung im Browser, nur Mail.ReadBasic."""
    id = "outlook_mail"
    name = "Outlook-Mails (Microsoft 365)"
    summary = "Gesendete und empfangene Mails Ihres Microsoft-365-Postfachs – Betreff, Absender, Zeit, kein Inhalt."
    description = ("Zeigt, wann Sie welche Mails geschrieben und bekommen haben – direkt aus Ihrem Postfach bei "
                   "Microsoft 365, unabhängig von der Outlook-App. Sie melden sich einmal im Browser an; Zeitspur "
                   "bekommt nur die Berechtigung „Mail.ReadBasic“: Betreff, Absender bzw. Empfänger und Uhrzeit aus "
                   "Posteingang und Gesendete Elemente, nie Mailtext oder Anhänge, und nur Ihr eigenes Postfach. "
                   "Admin-Rechte braucht es nicht, solange Ihre Organisation das Zustimmen durch Nutzer erlaubt.")
    category = "Kalender & Mail"
    icon = "✉️"
    lane = "Mails"
    label = "Mail"
    color = "#5c7cfa"
    network = "online"
    account = "app"
    records = "Betreff, Absender bzw. Empfänger und Zeitpunkt von Mails aus „Gesendete Elemente“ und dem Posteingang."
    privacy = ("Betreffzeilen und Namen Ihrer Korrespondenz landen (verschlüsselt) in der Datenbank – keine Mailtexte. "
               "Gespeichert wird nur das Anmelde-Token, verschlüsselt mit dem Schlüssel im Schlüsselbund.")
    setup_steps = (
        "Einmalig eine App registrieren: entra.microsoft.com › App-Registrierungen › Neue Registrierung, Name "
        "„Zeitspur“, „Nur Konten in diesem Organisationsverzeichnis“, Umleitungs-URI: Plattform „Öffentlicher "
        "Client/nativ (mobil und Desktop)“ mit http://localhost.",
        "Dort unter API-Berechtigungen › Berechtigung hinzufügen › Microsoft Graph › Delegierte Berechtigungen "
        "„Mail.ReadBasic“ wählen. Eine Administrator-Zustimmung ist nicht nötig.",
        "Anwendungs-ID (Client-ID) und Verzeichnis-ID (Mandant) aus der Übersicht hier eintragen und sichern.",
        "„Verbindung testen“ öffnet die Anmeldung im Browser – einmal anmelden und zustimmen, fertig.",
    )
    setting_fields = (
        Field("client_id", "Anwendungs-ID (Client-ID)", placeholder="00000000-0000-0000-0000-000000000000",
              help="Aus der Übersicht der App-Registrierung."),
        Field("tenant", "Verzeichnis-ID (Mandant)", optional=True, placeholder="beispiel.onmicrosoft.com",
              help="Mandanten-ID oder Domain. Leer: jedes Geschäftskonto (nur für Apps, die alle Organisationen "
                   "zulassen)."),
        Field("sent", "Gesendete Mails", kind="bool", default=True, optional=True),
        Field("received", "Empfangene Mails (Posteingang)", kind="bool", default=True, optional=True),
    )
    mac = True

    def __init__(self) -> None:
        self._login = None
        self._reader = None
        self._reader_key: tuple[str, str] | None = None

    def expected_errors(self) -> tuple[type[Exception], ...]:
        from .graph_mail import GraphMailError
        from .plugins import PluginError
        return (PluginError, GraphMailError)

    def check_settings(self, values: dict[str, Any]) -> None:
        from .graph_mail import check_client_id, check_tenant
        if values.get("client_id"):
            values["client_id"] = check_client_id(values["client_id"])
        values["tenant"] = "" if not values.get("tenant") else check_tenant(values["tenant"])

    # Das Aktualisierungs-Token liegt verschlüsselt bei den Zugangsdaten (es gibt kein Eingabefeld dafür).
    def has_credentials(self) -> bool:
        from . import credentials
        return credentials.exists(self.id)

    def clear_credentials(self) -> bool:
        from . import credentials
        self._reader = None
        return credentials.clear(self.id)

    def _save_token(self, token: str) -> None:
        from . import credentials
        credentials.save(self.id, {"refresh_token": token})

    def _load_token(self) -> str | None:
        return self.load_credentials().get("refresh_token") or None

    def _ids(self, cfg: "Config") -> tuple[str, str]:
        from .graph_mail import DEFAULT_TENANT
        s = self.settings(cfg)
        return s.get("client_id") or "", s.get("tenant") or DEFAULT_TENANT

    def not_ready_reason(self, cfg: "Config") -> str | None:
        s = self.settings(cfg)
        if not s.get("client_id"):
            return "Einstellung fehlt: Anwendungs-ID (Client-ID)"
        if not s.get("sent") and not s.get("received"):
            return "weder gesendete noch empfangene Mails ausgewählt"
        if self._login is not None and self._login.state != "fertig":
            return self._login.message
        if not self.has_credentials():
            return "Nicht bei Microsoft angemeldet – „Verbindung testen“ öffnet die Anmeldung."
        return None

    def _graph(self, cfg: "Config"):
        from .graph_mail import GraphMail
        key = self._ids(cfg)
        if self._reader is None or self._reader_key != key:
            self._reader = GraphMail(*key, load_refresh=self._load_token, save_refresh=self._save_token)
            self._reader_key = key
        return self._reader

    def test_connection(self, cfg: "Config") -> str:
        from . import timeutil
        from .graph_mail import GraphMailError, Login
        s = self.settings(cfg)
        if not s.get("client_id"):
            return "Nicht bereit: Anwendungs-ID (Client-ID) eintragen und sichern."
        if self._login is not None and self._login.state == "läuft":
            return "Die Anmeldung im Browser läuft noch – bitte dort abschließen."
        if not self.has_credentials():
            self._login = Login(*self._ids(cfg), on_token=self._save_token).start()
            return ("Der Browser ist geöffnet: bitte bei Microsoft anmelden und zustimmen. Danach erscheinen die "
                    "Mails beim nächsten Abgleich (spätestens in einer Viertelstunde).")
        try:
            now = timeutil.now_ms()
            rows = self._graph(cfg).fetch(now - 86_400_000, now, sent=bool(s.get("sent")),
                                          received=bool(s.get("received")))
        except GraphMailError as e:
            return f"Fehlgeschlagen: {e}"
        self._login = None
        return f"Verbunden. In den letzten 24 Stunden: {len(rows)} Mails."

    def fetch(self, ctx: SyncContext, start: date, end: date) -> list[dict]:
        from .graph_mail import GraphMailError
        s = self.settings(ctx.cfg)
        try:
            return self._graph(ctx.cfg).fetch(ctx.window_start, ctx.window_end, sent=bool(s.get("sent")),
                                              received=bool(s.get("received")))
        except GraphMailError as e:
            if "neu anmelden" in str(e):
                self.clear_credentials()             # abgelaufen oder widerrufen: neu anmelden lassen
            raise

    def on_remove(self, storage: "Storage") -> None:
        self._login = None
        self._reader = None


# Windows-Plugin-Id -> Mac-Gegenstück. Ids ohne Eintrag bleiben am Mac ausgeblendet (plugins.WINDOWS_ONLY).
COUNTERPARTS: dict[str, type[EventPlugin]] = {
    MacTimesPlugin.id: MacTimesPlugin,
    MacBrowserHistoryPlugin.id: MacBrowserHistoryPlugin,
    MacCallsPlugin.id: MacCallsPlugin,
    MacTeamsLocalPlugin.id: MacTeamsLocalPlugin,
    MacWifiPlugin.id: MacWifiPlugin,
    MacLocationPlugin.id: MacLocationPlugin,
    MacNotificationsPlugin.id: MacNotificationsPlugin,
    MacOutlookMailPlugin.id: MacOutlookMailPlugin,
}
# Mac-Plugins mit eigener Id (andere Quelle als unter Windows), eingereiht hinter dem genannten Windows-Plugin
ADDED_AFTER: dict[str, tuple[type[EventPlugin], ...]] = {
    "outlook": (MacCalendarPlugin,),
    "outlook_mail": (MacMailPlugin,),
}


def substitute(plugins: list[EventPlugin]) -> list[EventPlugin]:
    """Die Plugin-Liste mit Mac-Gegenstücken an der Stelle der Windows-Plugins (Reihenfolge bleibt)."""
    out: list[EventPlugin] = []
    for p in plugins:
        out.append(COUNTERPARTS[p.id]() if p.id in COUNTERPARTS else p)
        out += [cls() for cls in ADDED_AFTER.get(p.id, ())]
    return out
