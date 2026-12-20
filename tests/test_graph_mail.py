"""Outlook-Mails über Microsoft 365: Anmeldung (PKCE, lokale Rückleitung), Token, Mails lesen (erfundene Daten).

Microsoft wird nachgebaut - es geht kein Aufruf ins Netz."""
import base64
import hashlib
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

import pytest

from zeitspur import graph_mail as gm, httpclient

CLIENT = "11111111-2222-3333-4444-555555555555"
T = 1_790_000_000_000


def _follow_redirect(login, **params):
    """Was der Browser nach der Anmeldung tut: die Umleitungs-URI mit Code und state aufrufen."""
    query = urllib.parse.urlencode(params)
    url = login.redirect_uri.replace("localhost", "127.0.0.1") + "/?" + query
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


def _wait(login, timeout=5):
    import time
    end = time.monotonic() + timeout
    while login.state == "läuft" and time.monotonic() < end:
        time.sleep(0.05)


def test_anmeldung_mit_pkce_und_lokaler_rueckleitung():
    opened, posts, tokens = [], [], []

    def post(url, form):
        posts.append((url, form))
        return {"access_token": "zugriff-0000", "refresh_token": "erneuern-0000", "expires_in": 3600}

    login = gm.Login(CLIENT, "beispiel.onmicrosoft.com", on_token=tokens.append, open_browser=opened.append,
                     post=post).start()
    url = urllib.parse.urlsplit(opened[0])
    q = dict(urllib.parse.parse_qsl(url.query))
    assert url.hostname == "login.microsoftonline.com" and url.path == "/beispiel.onmicrosoft.com/oauth2/v2.0/authorize"
    assert q["scope"] == gm.SCOPES and "Mail.ReadBasic" in q["scope"] and "Mail.Read " not in q["scope"] + " "
    assert q["code_challenge_method"] == "S256" and q["redirect_uri"].startswith("http://localhost:")
    assert login.server.server_address[0] == "127.0.0.1"                   # nur lokal erreichbar
    with pytest.raises(urllib.error.HTTPError):                            # falscher state: abgelehnt
        _follow_redirect(login, code="fremd", state="falsch")
    status, page = _follow_redirect(login, code="code-0000", state=q["state"])
    assert status == 200 and "Angemeldet" in page and "code-0000" not in page
    _wait(login)
    assert login.state == "fertig" and tokens == ["erneuern-0000"]
    form = posts[0][1]
    assert form["grant_type"] == "authorization_code" and form["code"] == "code-0000"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
    assert challenge.decode() == q["code_challenge"]                         # PKCE passt zusammen


def test_anmeldung_abgelehnt_oder_zustimmung_noetig():
    login = gm.Login(CLIENT, "organizations", on_token=lambda t: pytest.fail("kein Token"),
                     open_browser=lambda url: None, post=lambda *a: pytest.fail("kein Tausch")).start()
    _follow_redirect(login, error="access_denied", state=login.server.state,
                     error_description="AADSTS65001: The user or administrator has not consented. Trace ID: x")
    _wait(login)
    assert login.state == "fehlgeschlagen" and "Administrators" in login.message and "Trace" not in login.message


def _reader(pages, refresh="erneuern-0000"):
    saved, gets = [], []

    def post(url, form):
        assert form["grant_type"] == "refresh_token" and form["refresh_token"] == refresh
        return {"access_token": "zugriff-0000", "refresh_token": "erneuern-0001", "expires_in": 3600}

    def get(url, token):
        gets.append(url)
        assert token == "zugriff-0000"
        return pages(url)

    return gm.GraphMail(CLIENT, "organizations", load_refresh=lambda: saved[-1] if saved else refresh,
                        save_refresh=saved.append, post=post, get=get), saved, gets


def test_mails_aus_posteingang_und_gesendeten_mit_seiten():
    second = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages?$skiptoken=2"

    def pages(url):
        if url == second:
            return {"value": [{"id": "B", "subject": "Termin", "receivedDateTime": "2026-09-21T13:00:00Z",
                               "from": {"emailAddress": {"name": "", "address": "erika@example.com"}}}]}
        if "/inbox/" in url:
            assert "receivedDateTime+ge" in url or "receivedDateTime%20ge" in url or "receivedDateTime ge" in \
                urllib.parse.unquote_plus(url)
            return {"value": [{"id": "A", "subject": "Rechnung 4711", "receivedDateTime": "2026-09-21T12:00:00Z",
                               "from": {"emailAddress": {"name": "Max Mustermann", "address": "max@example.com"}}}],
                    "@odata.nextLink": second}
        return {"value": [{"id": "C", "subject": "Angebot", "sentDateTime": "2026-09-21T14:00:00Z",
                           "toRecipients": [{"emailAddress": {"name": "Max Mustermann"}}],
                           "ccRecipients": [{"emailAddress": {"address": "team@example.com"}}]}]}

    reader, saved, gets = _reader(pages)
    rows = reader.fetch(T - 10 ** 8, T + 10 ** 8, sent=True, received=True)
    assert [r["subject"] for r in rows] == ["Von Max Mustermann: Rechnung 4711", "Von erika@example.com: Termin",
                                            "An Max Mustermann +1: Angebot"]
    assert rows[2]["category"] == "mail_sent" and rows[2]["attendees"] == "Max Mustermann; team@example.com"
    assert all(r["ext_id"].startswith("graph-") and len(r["ext_id"]) == 22 for r in rows)
    assert saved == ["erneuern-0001"]                                       # ausgetauschtes Token gespeichert
    assert all("$select" in urllib.parse.unquote(u) or "skiptoken" in u for u in gets)
    assert not any("body" in urllib.parse.unquote(u) for u in gets)         # nie der Mailtext


def test_fremde_weiterleitung_wird_abgelehnt():
    reader, _, _ = _reader(lambda url: {"value": [], "@odata.nextLink": "https://boese.example.com/x"})
    with pytest.raises(gm.GraphMailError, match="abgelehnt"):
        reader.fetch(T, T + 1, sent=False, received=True)


def test_abgelaufene_anmeldung_und_fehlende_anmeldung():
    reader = gm.GraphMail(CLIENT, "organizations", load_refresh=lambda: None, save_refresh=lambda t: None)
    with pytest.raises(gm.GraphMailError, match="Nicht bei Microsoft angemeldet"):
        reader.fetch(T, T + 1, sent=True, received=True)
    expired = gm.GraphMail(CLIENT, "organizations", load_refresh=lambda: "alt", save_refresh=lambda t: None,
                           post=lambda *a: {"error": "invalid_grant", "error_description": "AADSTS70008: expired"})
    with pytest.raises(gm.GraphMailError, match="melde dich neu an"):
        expired.fetch(T, T + 1, sent=True, received=True)


def test_graph_fehler_nennen_kein_token(monkeypatch):
    reader, _, _ = _reader(lambda url: (_ for _ in ()).throw(httpclient.HttpError("Zugriff verweigert (HTTP 403)",
                                                                                   403)))
    with pytest.raises(gm.GraphMailError) as e:
        reader.fetch(T, T + 1, sent=True, received=False)
    assert "zugriff-0000" not in str(e.value) and "erneuern" not in str(e.value)


@pytest.mark.parametrize("value, ok", [("", True), ("organizations", True), ("beispiel.de", True),
                                       ("11111111-2222-3333-4444-555555555555", True), ("../evil", False),
                                       ("a b", False)])
def test_mandant_wird_geprueft(value, ok):
    if ok:
        assert gm.check_tenant(value)
    else:
        with pytest.raises(ValueError):
            gm.check_tenant(value)


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac-Gegenstück")
def test_plugin_fuehrt_durch_einrichtung_und_anmeldung(monkeypatch):
    from zeitspur import credentials, plugins
    from zeitspur.config import Config

    p = plugins.get("outlook_mail")
    assert p.mac and p.lane == "Mails" and not p.credential_fields        # kein Token-Feld zum Abtippen
    cfg = Config(installed_plugins=["outlook_mail"])
    assert "Client-ID" in p.not_ready_reason(cfg)
    with pytest.raises(ValueError, match="Client-ID"):
        p.clean_settings({"client_id": "kein-guid"})
    clean = p.clean_settings({"client_id": CLIENT, "tenant": " beispiel.de ", "sent": True, "received": True})
    assert clean["tenant"] == "beispiel.de"
    cfg.plugin_settings = {"outlook_mail": clean}
    assert "Nicht bei Microsoft angemeldet" in p.not_ready_reason(cfg)
    started = []

    class FakeLogin:
        state, message = "läuft", "Anmeldung im Browser läuft …"

        def __init__(self, client_id, tenant, on_token):
            started.append((client_id, tenant))
            self.on_token = on_token

        def start(self):
            return self

    monkeypatch.setattr(gm, "Login", FakeLogin)
    monkeypatch.setattr(p, "_login", None)
    assert "Browser ist geöffnet" in p.test_connection(cfg) and started == [(CLIENT, "beispiel.de")]
    assert "läuft noch" in p.test_connection(cfg) and len(started) == 1
    p._login.on_token("erneuern-0000")                                     # Anmeldung abgeschlossen
    p._login.state = "fertig"
    assert credentials.load("outlook_mail") == {"refresh_token": "erneuern-0000"}
    assert b"erneuern" not in credentials.path("outlook_mail").read_bytes()   # verschlüsselt
    assert p.not_ready_reason(cfg) is None
    assert p.clear_credentials() and "Nicht bei Microsoft" in p.not_ready_reason(cfg)
    monkeypatch.setattr(p, "_login", None)
