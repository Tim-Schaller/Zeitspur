"""Schluesselbund-Schutz am Mac (mackeychain): Rundreise, Zweckbindung, festgenagelte Werte.

Laeuft auf jedem System mit einem Schluesselbund im Arbeitsspeicher; nur der letzte Test spricht den echten
Schluesselbund an - am Mac und nur auf ausdruecklichen Wunsch (ZEITSPUR_TEST_KEYCHAIN=1)."""
import hashlib
import os
import sys
import threading

import pytest

from tests.conftest import MemoryKeychain
from zeitspur import credentials, crypto, mackeychain


@pytest.fixture
def keychain(monkeypatch):
    store = MemoryKeychain()
    monkeypatch.setattr(mackeychain, "_store", store)
    monkeypatch.setattr(mackeychain, "_master_cache", None)
    return store


def _fingerprint(value) -> str:
    raw = value if isinstance(value, bytes) else value.encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def test_mac_werte_aendern_sich_nie():
    """Wie test_protocol.py fuer Windows: sonst sind Schluessel und Zugangsdaten am Mac unlesbar."""
    assert {
        "service": _fingerprint(mackeychain.SERVICE),
        "account": _fingerprint(mackeychain.ACCOUNT),
        "magic": _fingerprint(mackeychain.BLOB_MAGIC),
    } == {
        "service": "a5183e9f87519ebc",
        "account": "9793562319d47556",
        "magic": "e8c2f833642b66a3",
    }
    assert (mackeychain.MASTER_KEY_BYTES, mackeychain.NONCE_BYTES) == (32, 12)


def test_rundreise_und_kein_klartext(keychain):
    blob = mackeychain.protect(b"geheimer Inhalt", b"Zweck-A")
    assert b"geheimer Inhalt" not in blob and blob.startswith(mackeychain.BLOB_MAGIC)
    assert mackeychain.unprotect(blob, b"Zweck-A") == b"geheimer Inhalt"
    assert list(keychain.items) == [(mackeychain.SERVICE, mackeychain.ACCOUNT)]


def test_zweck_ist_gebunden(keychain):
    blob = mackeychain.protect(b"x", b"Zweck-A")
    with pytest.raises(crypto.KeyProtectionError):
        mackeychain.unprotect(blob, b"Zweck-B")


def test_veraenderte_datei_faellt_auf(keychain):
    blob = bytearray(mackeychain.protect(b"inhalt", b"Z"))
    blob[-1] ^= 0x01
    with pytest.raises(crypto.KeyProtectionError):
        mackeychain.unprotect(bytes(blob), b"Z")


def test_fremdes_format_wird_klar_abgelehnt(keychain):
    with pytest.raises(crypto.KeyProtectionError, match="Unbekanntes Format"):
        mackeychain.unprotect(b"\x01\x00\x00\x00" + os.urandom(60), b"Z")   # etwa ein DPAPI-Blob von Windows


def test_fehlender_schutzschluessel_wird_nicht_neu_angelegt(keychain, monkeypatch):
    blob = mackeychain.protect(b"inhalt", b"Z")
    keychain.items.clear()
    monkeypatch.setattr(mackeychain, "_master_cache", None)
    with pytest.raises(crypto.KeyProtectionError, match="fehlt"):
        mackeychain.unprotect(blob, b"Z")
    assert keychain.items == {}   # Entschluesseln legt nie einen neuen Schluessel an


def test_gleichzeitiges_anlegen_ergibt_einen_schluessel(keychain):
    barrier = threading.Barrier(6)
    blobs, errors = [], []

    def run():
        try:
            barrier.wait()
            blobs.append(mackeychain.protect(b"gleich", b"Z"))
        except Exception as e:   # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=run) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert errors == [] and len(keychain.items) == 1
    assert all(mackeychain.unprotect(b, b"Z") == b"gleich" for b in blobs)


def test_anderer_prozess_war_schneller(keychain, monkeypatch):
    """SecItemAdd meldet 'gibt es schon': dann gilt der vorhandene Schluessel, nicht der eigene."""
    other = os.urandom(32)
    real_add = keychain.add

    def add_late(service, account, value):
        real_add(service, account, other)
        return False

    monkeypatch.setattr(keychain, "add", add_late)
    assert mackeychain.master_key(create=True) == other


def test_gesperrter_schluesselbund_meldet_sich_klar(monkeypatch):
    class Locked:
        def get(self, service, account):
            raise mackeychain.KeychainUnavailable(mackeychain._status_text(mackeychain.ERR_SEC_INTERACTION_NOT_ALLOWED))

    monkeypatch.setattr(mackeychain, "_store", Locked())
    monkeypatch.setattr(mackeychain, "_master_cache", None)
    with pytest.raises(crypto.KeyProtectionError, match="gesperrt"):
        mackeychain.protect(b"x", b"Z")


@pytest.mark.skipif(sys.platform != "darwin", reason="Schluesselbund nur am Mac")
def test_crypto_und_zugangsdaten_laufen_am_mac_ueber_den_schluesselbund(keychain, data_dir):
    key = crypto.load_or_create_key(data_dir / "key.bin")
    raw = (data_dir / "key.bin").read_bytes()
    assert raw.startswith(mackeychain.BLOB_MAGIC) and key not in raw
    assert crypto.load_or_create_key(data_dir / "key.bin") == key
    assert crypto.unprotect_key(raw) == key
    credentials.save("langdock", {"token": "token-0123456789abcdef"})
    stored = credentials.path("langdock").read_bytes()
    assert b"token-0123456789abcdef" not in stored
    assert credentials.load("langdock") == {"token": "token-0123456789abcdef"}
    # Zweckbindung: die Zugangsdaten eines Plugins sind nicht als Datenbankschluessel lesbar
    with pytest.raises(crypto.KeyProtectionError):
        crypto.unprotect_key(stored)


@pytest.mark.skipif(sys.platform != "darwin" or os.environ.get("ZEITSPUR_TEST_KEYCHAIN") != "1",
                    reason="echter Schluesselbund nur am Mac und nur mit ZEITSPUR_TEST_KEYCHAIN=1")
def test_echter_schluesselbund_mit_eigenem_testeintrag(monkeypatch):
    """Legt einen Eintrag unter einem eigenen Dienstnamen an und raeumt ihn wieder weg - Zeitspur selbst bleibt unberuehrt."""
    service = "Zeitspur-Test"
    store = mackeychain._SystemKeychain()
    store.delete(service, mackeychain.ACCOUNT)
    monkeypatch.setattr(mackeychain, "_store", store)
    monkeypatch.setattr(mackeychain, "_service", service)
    monkeypatch.setattr(mackeychain, "_master_cache", None)
    try:
        blob = mackeychain.protect(b"inhalt", b"Z")
        monkeypatch.setattr(mackeychain, "_master_cache", None)
        assert mackeychain.unprotect(blob, b"Z") == b"inhalt"
        assert store.get(service, mackeychain.ACCOUNT) is not None
    finally:
        assert store.delete(service, mackeychain.ACCOUNT)
    assert store.get(service, mackeychain.ACCOUNT) is None
