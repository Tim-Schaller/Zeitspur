"""Apple Mail: Envelope Index -> gesendete und empfangene Mails (erfundene Daten)."""
import json
import sqlite3
import sys

import pytest

from zeitspur import macmail, plugins
from zeitspur.config import Config

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Apple Mail")

T = 1_790_000_000_000
H = 3_600_000


def _index(root, mails, recipients=()):
    index = root / "V10" / "MailData" / "Envelope Index"
    index.parent.mkdir(parents=True)
    (root / "V9" / "MailData").mkdir(parents=True)            # ältere Version ohne Index: wird übergangen
    con = sqlite3.connect(index)
    con.executescript("""
        CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url TEXT UNIQUE);
        CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY, subject TEXT);
        CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
        CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, sender INTEGER, subject INTEGER, date_sent INTEGER,
                               date_received INTEGER, mailbox INTEGER, deleted INTEGER DEFAULT 0);
        CREATE TABLE recipients (ROWID INTEGER PRIMARY KEY, message INTEGER, type INTEGER, address INTEGER,
                                 position INTEGER);
        INSERT INTO mailboxes VALUES (1, 'imap://0000-KONTO/INBOX'), (2, 'imap://0000-KONTO/Sent%20Messages'),
                                     (3, 'ews://1111-KONTO/Gesendete%20Elemente'), (4, 'imap://0000-KONTO/Archiv'),
                                     (5, 'ews://1111-KONTO/Posteingang');
        INSERT INTO addresses VALUES (1, 'max@example.com', 'Max Mustermann'), (2, 'erika@example.com', ''),
                                     (3, 'ich@example.com', 'Ich'), (4, 'team@example.com', '"Team"');
    """)
    for i, (mailbox, subject, sender, sent_s, received_s, deleted) in enumerate(mails, start=1):
        con.execute("INSERT INTO subjects VALUES (?, ?)", (i, subject))
        con.execute("INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (i, sender, i, sent_s, received_s, mailbox, deleted))
    for message, kind, address, position in recipients:
        con.execute("INSERT INTO recipients (message, type, address, position) VALUES (?, ?, ?, ?)",
                    (message, kind, address, position))
    con.commit()
    con.close()
    return index


def test_posteingang_und_gesendete_mails_werden_zu_zeilen(tmp_path):
    s = T // 1000
    index = _index(tmp_path, [
        (1, "Rechnung 4711", 1, s - 60, s, 0),                    # Posteingang
        (2, "Angebot", 3, s + 3600, s + 3601, 0),                 # gesendet (IMAP)
        (3, "Protokoll", 3, s + 7200, s + 7200, 0),               # gesendet (Exchange, deutsch)
        (4, "Archiviert", 1, s, s, 0),                            # anderer Ordner: nicht
        (1, "Gelöscht", 2, s, s, 1),                              # gelöscht: nicht
        (5, None, 2, s + 10, s + 20, 0),                          # Posteingang auf Deutsch, ohne Betreff
        (1, "Zu alt", 1, s - 86_400 * 30, s - 86_400 * 30, 0),
    ], recipients=[(2, 0, 1, 0), (2, 1, 2, 1), (2, 2, 4, 2), (3, 0, 4, 0)])
    rows = macmail.read_mails(index, T - H, T + 3 * H)
    assert [r["subject"] for r in rows] == [
        "Von Max Mustermann: Rechnung 4711", "Von erika@example.com: (ohne Betreff)",
        "An Max Mustermann +1: Angebot", "An Team: Protokoll"]
    sent = rows[2]
    assert sent["category"] == "mail_sent" and sent["ts_start"] == T + H        # gesendet zählt mit date_sent
    assert sent["attendees"] == "Max Mustermann; erika@example.com"            # Blindkopie bleibt draußen
    assert rows[0]["category"] == "mail_received" and rows[0]["organizer"] == "Max Mustermann"
    assert all(r["ext_id"].startswith("mail-") for r in rows)
    only_sent = macmail.read_mails(index, T - H, T + 3 * H, received=False)
    assert {r["category"] for r in only_sent} == {"mail_sent"}


@pytest.mark.parametrize("url, kind", [
    ("imap://X/INBOX", "inbox"), ("ews://X/Inbox", "inbox"), ("imap://X/Sent%20Items", "sent"),
    ("imap://X/%5BGmail%5D/Sent%20Mail", "sent"), ("imap://X/%5BGmail%5D/Gesendet", "sent"),
    ("local:///Sent", "sent"), ("imap://X/Entw%C3%BCrfe", None), ("imap://X/", None), (None, None),
])
def test_ordner_werden_am_namen_erkannt(url, kind):
    assert macmail.folder_kind(url) == kind


def test_ohne_festplattenvollzugriff_oder_ohne_mail_eine_klare_meldung(tmp_path, monkeypatch):
    with pytest.raises(macmail.MailBlocked, match="nicht eingerichtet"):
        macmail.find_index(tmp_path / "fehlt")
    real_iterdir = type(tmp_path).iterdir

    def deny(self):
        if self.name == "Mail":
            raise PermissionError(1, "Operation not permitted")
        return real_iterdir(self)

    (tmp_path / "Mail").mkdir()
    monkeypatch.setattr(type(tmp_path), "iterdir", deny)
    with pytest.raises(macmail.MailBlocked, match="Festplattenvollzugriff"):
        macmail.find_index(tmp_path / "Mail")


def test_plugin_meldet_die_sperre_und_versucht_es_spaeter_neu(monkeypatch):
    from zeitspur import timeutil

    p = plugins.get("mac_mail")
    monkeypatch.setattr(p, "_blocked", None)
    now = [T]
    monkeypatch.setattr(timeutil, "now_ms", lambda: now[0])

    def blocked(*a, **k):
        raise macmail.MailBlocked(macmail.FDA_HINT)

    monkeypatch.setattr(macmail, "fetch", blocked)
    with pytest.raises(macmail.MailBlocked):
        p.fetch(plugins.SyncContext(Config(), None, T, T + 1), None, None)
    cfg = Config(installed_plugins=["mac_mail"])
    assert "Festplattenvollzugriff" in p.not_ready_reason(cfg)
    now[0] = T + p.BLOCKED_RETRY_MS + 1
    assert p.not_ready_reason(cfg) is None
    assert p.lane == "Mails" and p.mac
