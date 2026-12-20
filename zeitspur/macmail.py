"""Apple Mail: wann welche Mail gesendet bzw. empfangen wurde - Betreff, Absender bzw. Empfänger, Uhrzeit, nie der
Mailtext. Zeilen wie outlook_mail.build_row (Zeitstrahl-Zeile "Mails").

Gelesen wird der Index von Apple Mail - nur lesend, direkt aus der Datei:
    ~/Library/Mail/V<n>/MailData/Envelope Index      (SQLite; die höchste Version gilt)
    messages   (sender -> addresses, subject -> subjects, mailbox -> mailboxes, date_sent/date_received in
                Sekunden seit 1970, deleted)
    recipients (message, address -> addresses, type 0 = An, 1 = Kopie, 2 = Blindkopie)
    mailboxes  (url, etwa imap://<Konto>/INBOX oder ews://<Konto>/Sent%20Items)
Wie unter Windows zählen nur der Posteingang und die gesendeten Mails jedes Kontos - erkannt am Ordnernamen in der
url. Apple Mail hält auch ältere Mails vor; geholt wird das übliche Fenster um heute.

macOS schützt den Ordner: lesbar erst mit Festplattenvollzugriff für Zeitspur. Ohne ihn meldet das Plugin das,
statt still nichts zu liefern; nur der Abgleich eines hinzugefügten Plugins fasst den Ordner an.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import urllib.parse
from pathlib import Path

from . import browser_history, outlook_mail

log = logging.getLogger(__name__)

SOURCE = "mac_mail"
FDA_HINT = ("Festplattenvollzugriff für Zeitspur einschalten (Systemeinstellungen › Datenschutz & Sicherheit › "
            "Festplattenvollzugriff)")
MAX_ROWS = 5000
# Ordnernamen (letzter Teil der url, klein geschrieben) - Konten auf Englisch und Deutsch, IMAP, Exchange, Gmail
SENT_NAMES = {"sent", "sent messages", "sent items", "sent mail", "gesendet", "gesendete objekte",
              "gesendete elemente", "gesendete nachrichten"}
INBOX_NAMES = {"inbox", "posteingang"}


class MailBlocked(Exception):
    """macOS verweigert das Lesen (Festplattenvollzugriff fehlt) - oder Apple Mail ist nicht eingerichtet."""


def mail_dir() -> Path:
    return Path.home() / "Library" / "Mail"


def find_index(root: Path | None = None) -> Path:
    """Pfad zum Envelope Index der neuesten Mail-Version. Wirft MailBlocked."""
    root = root or mail_dir()
    try:
        versions = [p for p in root.iterdir() if re.fullmatch(r"V\d+", p.name)]
    except FileNotFoundError as e:
        raise MailBlocked("Apple Mail ist auf diesem Mac nicht eingerichtet") from e
    except PermissionError as e:
        raise MailBlocked(FDA_HINT) from e
    for version in sorted(versions, key=lambda p: int(p.name[1:]), reverse=True):
        index = version / "MailData" / "Envelope Index"
        if index.is_file():
            return index
    raise MailBlocked("Apple Mail hat noch keine Mails abgelegt")


def folder_kind(url: str | None) -> str | None:
    """'sent', 'inbox' oder None für einen Postfach-Ordner (aus seiner url)."""
    if not url:
        return None
    path = urllib.parse.unquote(urllib.parse.urlsplit(url).path or "").strip("/")
    if not path:
        return None
    last = path.rsplit("/", 1)[-1].strip().casefold()
    if last in INBOX_NAMES:
        return "inbox"
    if last in SENT_NAMES:
        return "sent"
    return None


def _person(address: str | None, comment: str | None) -> str | None:
    name = (comment or "").strip().strip('"')
    return name or (address or "").strip() or None


def read_mails(index: Path, start_ms: int, end_ms: int, *, sent: bool = True, received: bool = True) -> list[dict]:
    """Mails im Zeitraum als Zeilen. Gesendet zählt mit date_sent, empfangen mit date_received."""
    con = browser_history._open(index)          # nur lesend; Mail schreibt nebenher (WAL)
    try:
        boxes = {rowid: folder_kind(url) for rowid, url in con.execute("SELECT ROWID, url FROM mailboxes")}
        wanted = {b for b, kind in boxes.items() if (kind == "sent" and sent) or (kind == "inbox" and received)}
        if not wanted:
            return []
        marks = ",".join("?" * len(wanted))
        rows = con.execute(
            "SELECT m.ROWID, m.mailbox, m.date_sent, m.date_received, s.subject, a.address, a.comment "
            "FROM messages m LEFT JOIN subjects s ON s.ROWID = m.subject LEFT JOIN addresses a ON a.ROWID = m.sender "
            f"WHERE m.mailbox IN ({marks}) AND m.deleted = 0 "
            "AND COALESCE(m.date_received, m.date_sent) >= ? AND COALESCE(m.date_sent, m.date_received) < ? "
            "ORDER BY m.ROWID DESC LIMIT ?",
            (*wanted, start_ms // 1000 - 86_400, end_ms // 1000 + 86_400, MAX_ROWS)).fetchall()
        recipients: dict[int, list[str]] = {}
        sent_ids = [r[0] for r in rows if boxes.get(r[1]) == "sent"]
        for chunk in range(0, len(sent_ids), 500):
            part = sent_ids[chunk:chunk + 500]
            for message, address, comment in con.execute(
                    "SELECT r.message, a.address, a.comment FROM recipients r JOIN addresses a ON a.ROWID = r.address "
                    f"WHERE r.message IN ({','.join('?' * len(part))}) AND r.type IN (0, 1) "
                    "ORDER BY r.message, r.type, r.position", part):
                person = _person(address, comment)
                if person:
                    recipients.setdefault(message, []).append(person)
    finally:
        con.close()
    out = []
    for rowid, mailbox, date_sent, date_received, subject, address, comment in rows:
        kind = "sent" if boxes.get(mailbox) == "sent" else "received"
        seconds = (date_sent if kind == "sent" else date_received) or date_received or date_sent
        if not seconds:
            continue
        ts = int(seconds) * 1000
        if not (start_ms <= ts < end_ms):
            continue
        row = outlook_mail.build_row(kind=kind, subject=subject or "", ts_ms=ts, sender=_person(address, comment),
                                     recipients=recipients.get(rowid, []), entry_id=f"mail-{rowid}")
        out.append(row)
    return sorted(out, key=lambda r: r["ts_start"])


def fetch(start_ms: int, end_ms: int, *, sent: bool, received: bool) -> list[dict]:
    index = find_index()
    try:
        return read_mails(index, start_ms, end_ms, sent=sent, received=received)
    except sqlite3.OperationalError as e:
        if "unable to open" in str(e).lower() or "authorization" in str(e).lower():
            raise MailBlocked(FDA_HINT) from e
        raise


def describe() -> str:
    try:
        index = find_index()
        con = browser_history._open(index)
        try:
            kinds = [folder_kind(url) for (url,) in con.execute("SELECT url FROM mailboxes")]
        finally:
            con.close()
    except MailBlocked as e:
        return f"Nicht lesbar: {e}."
    except sqlite3.Error as e:
        return f"Apple Mail nicht lesbar: {e}"
    inboxes, sents = kinds.count("inbox"), kinds.count("sent")
    if not inboxes and not sents:
        return "Bereit, aber Apple Mail hat noch kein Postfach mit Posteingang oder gesendeten Mails."
    return f"Bereit. Gelesen werden {inboxes} Posteingänge und {sents} Ordner mit gesendeten Mails."
