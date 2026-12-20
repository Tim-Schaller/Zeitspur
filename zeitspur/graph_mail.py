"""Outlook-Mails über Microsoft 365 (Microsoft Graph) - mit eigener Anmeldung, ohne Admin-Rechte.

Das neue Outlook für Mac legt seine Mails in einem undokumentierten Format ab (HxStore), das klassische Outlook über
COM gibt es dort nicht. Zeitspur fragt deshalb Microsoft 365 selbst - im Namen des angemeldeten Nutzers und nur mit
der Berechtigung Mail.ReadBasic: Betreff, Absender, Empfänger und Zeit, nie der Mailtext oder Anhänge, und nur das
eigene Postfach. Diese Berechtigung darf jeder Nutzer selbst erteilen, solange seine Organisation das Zustimmen
durch Nutzer nicht abgeschaltet hat.

Anmeldung wie bei Desktop-Apps empfohlen: Autorisierungscode mit PKCE im Browser, Rückleitung an einen kurzlebigen
Empfänger auf 127.0.0.1 (nur lokal erreichbar, prüft state, nimmt genau eine Antwort an). Gespeichert wird nur das
Aktualisierungs-Token, verschlüsselt wie alle Zugangsdaten (credentials, Schlüssel im Schlüsselbund); das
Zugriffs-Token lebt nur im Arbeitsspeicher. Tokens und Codes erscheinen nie in Protokollen oder Meldungen.

Gebraucht wird eine App-Registrierung (Client-ID) als "öffentlicher Client" mit Umleitungs-URI http://localhost -
die kann ein Nutzer in vielen Organisationen selbst anlegen (README). Ein Geheimnis gibt es dabei nicht.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable

from . import __version__, httpclient, outlook_mail

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_HOST = "graph.microsoft.com"
SCOPES = "offline_access https://graph.microsoft.com/Mail.ReadBasic"
DEFAULT_TENANT = "organizations"
LOGIN_TIMEOUT_S = 300
PAGE_SIZE = 100
MAX_MAILS = 3000                     # je Ordner und Abgleich
MAX_RECIPIENTS = outlook_mail.MAX_RECIPIENTS
_TENANT = re.compile(r"^(organizations|common|consumers|[0-9a-fA-F-]{36}|[A-Za-z0-9.-]+\.[A-Za-z]{2,})$")
_CLIENT = re.compile(r"^[0-9a-fA-F-]{36}$")
DONE_PAGE = ("<!doctype html><meta charset=utf-8><title>Zeitspur</title><body style=\"font:16px -apple-system,"
             "sans-serif;margin:3em\"><h2>{title}</h2><p>{text}</p></body>")


class GraphMailError(Exception):
    """Erwartbarer Fehler (nicht angemeldet, Zustimmung fehlt, Dienst nicht erreichbar) - ohne Geheimnisse."""


def check_tenant(value: str) -> str:
    value = (value or "").strip() or DEFAULT_TENANT
    if not _TENANT.match(value):
        raise ValueError("Mandant: Mandanten-ID, Domain (z. B. beispiel.de) oder leer lassen")
    return value


def check_client_id(value: str) -> str:
    value = (value or "").strip()
    if not _CLIENT.match(value):
        raise ValueError("Client-ID: die Anwendungs-ID (GUID) aus der App-Registrierung")
    return value


# ---------------------------------------------------------------- HTTP

def _post_form(url: str, form: dict[str, str]) -> dict:
    """POST an den Token-Endpunkt; liefert JSON - auch bei Fehlerantworten (error, error_description)."""
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode("ascii"), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded",
                                          "Accept": "application/json", "User-Agent": f"Zeitspur/{__version__}"})
    try:
        with httpclient._opener().open(req, timeout=httpclient.TIMEOUT_S) as resp:
            body = resp.read(httpclient.MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        body = e.read(httpclient.MAX_BYTES + 1)
    except urllib.error.URLError as e:
        raise GraphMailError(f"Microsoft-Anmeldung nicht erreichbar: {type(e.reason).__name__}") from None
    except TimeoutError:
        raise GraphMailError("Microsoft-Anmeldung antwortet nicht (Zeitüberschreitung).") from None
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise GraphMailError("Microsoft-Anmeldung hat keine gültige Antwort geliefert.") from None


def _token_error(data: dict) -> str:
    """Verständliche Meldung zu einer Fehlerantwort - die Beschreibung von Microsoft ohne Korrelations-Ids."""
    code = str(data.get("error") or "")
    desc = str(data.get("error_description") or "").split("\r\n")[0].split(" Trace ID")[0][:240]
    if "AADSTS65001" in desc or "AADSTS90094" in desc or "consent" in code:
        return ("Ihre Organisation verlangt für diese Berechtigung die Zustimmung eines Administrators "
                "(Mail.ReadBasic).")
    if code == "invalid_grant":
        return "Die Anmeldung ist abgelaufen oder wurde widerrufen – bitte neu anmelden."
    return f"Microsoft lehnt ab: {desc or code or 'unbekannter Fehler'}"


# ---------------------------------------------------------------- Anmeldung (Autorisierungscode + PKCE)

def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
    return verifier, challenge.decode("ascii")


class _Callback(HTTPServer):
    """Nimmt genau eine Rückleitung entgegen."""
    state: str
    result: dict[str, str] | None = None
    done: threading.Event


class _Handler(BaseHTTPRequestHandler):
    server: _Callback

    def do_GET(self):  # noqa: N802 - Name von BaseHTTPRequestHandler vorgegeben
        parts = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(parts.query))
        if parts.path != "/" or query.get("state") != self.server.state or self.server.result is not None:
            self.send_error(404)
            return
        self.server.result = {k: query[k] for k in ("code", "error", "error_description") if k in query}
        ok = "code" in query
        page = DONE_PAGE.format(title="Angemeldet" if ok else "Anmeldung fehlgeschlagen",
                                text="Zeitspur liest jetzt Ihre Outlook-Mails. Sie können dieses Fenster schließen."
                                if ok else "Bitte in Zeitspur unter Plugins › Outlook-Mails nachsehen.")
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        self.server.done.set()

    def log_message(self, *args):   # nichts protokollieren - die Adresse enthält den Code
        pass


def _open_browser(url: str) -> None:
    try:
        from AppKit import NSWorkspace
        from Foundation import NSURL
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))
    except Exception:
        import webbrowser
        webbrowser.open(url)


class Login:
    """Eine Anmeldung im Browser, im Hintergrund. state: 'läuft', 'fertig' oder 'fehlgeschlagen'."""

    def __init__(self, client_id: str, tenant: str, on_token: Callable[[str], None],
                 open_browser: Callable[[str], None] = _open_browser, post=_post_form) -> None:
        self.client_id, self.tenant = client_id, tenant
        self._on_token, self._open, self._post = on_token, open_browser, post
        self.state = "läuft"
        self.message = "Anmeldung im Browser läuft …"
        self.server = _Callback(("127.0.0.1", 0), _Handler)
        self.server.state = secrets.token_urlsafe(24)
        self.server.done = threading.Event()
        self.server.timeout = 1
        self._verifier, challenge = _pkce()
        self.redirect_uri = f"http://localhost:{self.server.server_address[1]}"
        self.url = AUTHORIZE_URL.format(tenant=urllib.parse.quote(tenant)) + "?" + urllib.parse.urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": self.redirect_uri,
            "response_mode": "query", "scope": SCOPES, "state": self.server.state,
            "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"})

    def start(self) -> "Login":
        threading.Thread(target=self._run, name="graph-login", daemon=True).start()
        self._open(self.url)
        return self

    def _run(self) -> None:
        try:
            deadline = LOGIN_TIMEOUT_S
            while not self.server.done.is_set() and deadline > 0:
                self.server.handle_request()          # wartet höchstens server.timeout
                deadline -= self.server.timeout
            result = self.server.result
            if not result:
                self._fail("Keine Anmeldung im Browser innerhalb von 5 Minuten.")
                return
            if "code" not in result:
                self._fail(_token_error({"error": result.get("error"),
                                         "error_description": result.get("error_description")}))
                return
            data = self._post(TOKEN_URL.format(tenant=urllib.parse.quote(self.tenant)), {
                "client_id": self.client_id, "grant_type": "authorization_code", "code": result["code"],
                "redirect_uri": self.redirect_uri, "code_verifier": self._verifier, "scope": SCOPES})
            if not data.get("refresh_token"):
                self._fail(_token_error(data))
                return
            self._on_token(str(data["refresh_token"]))
            self.state, self.message = "fertig", "Angemeldet."
        except GraphMailError as e:
            self._fail(str(e))
        except Exception:
            log.exception("Microsoft-Anmeldung fehlgeschlagen")
            self._fail("Die Anmeldung ist unerwartet fehlgeschlagen (Details im Protokoll).")
        finally:
            self.server.server_close()

    def _fail(self, message: str) -> None:
        self.state, self.message = "fehlgeschlagen", message
        log.warning("Microsoft-Anmeldung: %s", message)


# ---------------------------------------------------------------- Mails lesen

class GraphMail:
    """Zugriffs-Token aus dem gespeicherten Aktualisierungs-Token; liest Posteingang und Gesendete."""

    def __init__(self, client_id: str, tenant: str, load_refresh: Callable[[], str | None],
                 save_refresh: Callable[[str], None], post=_post_form, get=None) -> None:
        self.client_id, self.tenant = client_id, tenant
        self._load, self._save, self._post = load_refresh, save_refresh, post
        self._get = get or (lambda url, token: httpclient.get_json(url, headers={"Authorization": f"Bearer {token}"}))
        self._access: tuple[str, float] | None = None

    def _token(self) -> str:
        import time
        if self._access and self._access[1] > time.monotonic() + 60:
            return self._access[0]
        refresh = self._load()
        if not refresh:
            raise GraphMailError("Nicht bei Microsoft angemeldet.")
        data = self._post(TOKEN_URL.format(tenant=urllib.parse.quote(self.tenant)), {
            "client_id": self.client_id, "grant_type": "refresh_token", "refresh_token": refresh, "scope": SCOPES})
        if not data.get("access_token"):
            raise GraphMailError(_token_error(data))
        if data.get("refresh_token") and data["refresh_token"] != refresh:
            self._save(str(data["refresh_token"]))        # Microsoft tauscht es aus - das neue gilt
        self._access = (str(data["access_token"]), time.monotonic() + float(data.get("expires_in") or 3600))
        return self._access[0]

    def _pages(self, url: str) -> list[dict]:
        out: list[dict] = []
        while url and len(out) < MAX_MAILS:
            if urllib.parse.urlsplit(url).hostname != GRAPH_HOST or not url.startswith("https://"):
                raise GraphMailError("Unerwartete Weiterleitung von Microsoft Graph abgelehnt.")
            try:
                data = self._get(url, self._token())
            except httpclient.HttpError as e:
                if e.status == 401:
                    self._access = None
                raise GraphMailError(f"Microsoft Graph: {e}") from None
            out += [m for m in data.get("value") or [] if isinstance(m, dict)]
            url = data.get("@odata.nextLink")
        return out[:MAX_MAILS]

    def fetch(self, start_ms: int, end_ms: int, *, sent: bool, received: bool) -> list[dict]:
        rows: list[dict] = []
        lo, hi = _iso(start_ms), _iso(end_ms)
        if received:
            url = (f"{GRAPH}/me/mailFolders/inbox/messages?" + urllib.parse.urlencode({
                "$select": "id,subject,from,receivedDateTime",
                "$filter": f"receivedDateTime ge {lo} and receivedDateTime lt {hi}",
                "$orderby": "receivedDateTime desc", "$top": str(PAGE_SIZE)}))
            for m in self._pages(url):
                ts = _ms(m.get("receivedDateTime"))
                if ts is not None:
                    rows.append(outlook_mail.build_row(kind="received", subject=m.get("subject") or "", ts_ms=ts,
                                                       sender=_person((m.get("from") or {}).get("emailAddress")),
                                                       recipients=[], entry_id=f"graph-{_short(m.get('id'))}"))
        if sent:
            url = (f"{GRAPH}/me/mailFolders/sentitems/messages?" + urllib.parse.urlencode({
                "$select": "id,subject,toRecipients,ccRecipients,sentDateTime",
                "$filter": f"sentDateTime ge {lo} and sentDateTime lt {hi}",
                "$orderby": "sentDateTime desc", "$top": str(PAGE_SIZE)}))
            for m in self._pages(url):
                ts = _ms(m.get("sentDateTime"))
                if ts is None:
                    continue
                people = [_person(r.get("emailAddress")) for r in
                          (m.get("toRecipients") or []) + (m.get("ccRecipients") or []) if isinstance(r, dict)]
                rows.append(outlook_mail.build_row(kind="sent", subject=m.get("subject") or "", ts_ms=ts, sender=None,
                                                   recipients=[p for p in people if p][:MAX_RECIPIENTS],
                                                   entry_id=f"graph-{_short(m.get('id'))}"))
        return sorted(rows, key=lambda r: r["ts_start"])


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ms(value: Any) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def _person(address: Any) -> str | None:
    if not isinstance(address, dict):
        return None
    name = str(address.get("name") or "").strip()
    return name or str(address.get("address") or "").strip() or None


def _short(message_id: Any) -> str:
    """Kurze, stabile Kennung (die Graph-Id ist sehr lang)."""
    return hashlib.sha1(str(message_id or "").encode("utf-8")).hexdigest()[:16]
