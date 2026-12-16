"""Schutz von Datenbankschluessel und Zugangsdaten am Mac: Schluesselbund statt DPAPI.

Unter Windows bindet DPAPI key.bin und die Zugangsdaten-Dateien an das Benutzerkonto. Am Mac uebernimmt das ein
Schutzschluessel (256 Bit, zufaellig) im Anmelde-Schluesselbund des Benutzers (Dienst "Zeitspur"). Mit ihm
verschluesselt Zeitspur dieselben Dateien per AES-256-GCM; die Zweckkennung - unter Windows die DPAPI-Zusatzentropie,
z. B. crypto.ENTROPY - geht als zusaetzlich authentifizierte Daten ein. Ein Blob laesst sich so keinem anderen Zweck
unterschieben, und auf der Platte liegt nie etwas im Klartext.

Der Eintrag wird nicht ueber iCloud abgeglichen: Eine kopierte Datei ist auf einem anderen Mac nicht lesbar (wie bei
DPAPI). Ohne Rueckfrage darf ihn nur das Programm lesen, das ihn angelegt hat; jedes andere fragt macOS erst nach.

Die Windows-Werte (DPAPI-Entropien) bleiben unberuehrt. Die Mac-Werte hier sind ebenso festgenagelt
(tests/test_mac_keychain.py): Aendern sie sich, sind Schluessel und Zugangsdaten unlesbar.
"""
from __future__ import annotations

import logging
import os
import secrets
import threading

from .crypto import KeyProtectionError

log = logging.getLogger(__name__)

SERVICE = "Zeitspur"
ACCOUNT = "Schutzschlüssel"
LABEL = "Zeitspur"
DESCRIPTION = "Schützt Datenbankschlüssel und Zugangsdaten von Zeitspur"
BLOB_MAGIC = b"ZSKC1"          # Zeitspur-Schluesselbund-Blob, Version 1: MAGIC | Nonce (12) | Chiffrat mit Tag
MASTER_KEY_BYTES = 32
NONCE_BYTES = 12

# OSStatus-Werte des Security-Frameworks (SecBase.h)
ERR_SEC_SUCCESS = 0
ERR_SEC_ITEM_NOT_FOUND = -25300
ERR_SEC_DUPLICATE_ITEM = -25299
ERR_SEC_INTERACTION_NOT_ALLOWED = -25308
ERR_SEC_USER_CANCELED = -128
ERR_SEC_AUTH_FAILED = -25293


class KeychainUnavailable(KeyProtectionError):
    """Der Schluesselbund verweigert den Zugriff (gesperrt, abgelehnt) - die Daten selbst sind nicht beschaedigt."""


def _status_text(status: int) -> str:
    if status == ERR_SEC_INTERACTION_NOT_ALLOWED:
        return "Der Schlüsselbund ist gesperrt (Mac nach dem Anmelden noch nicht entsperrt?)"
    if status in (ERR_SEC_USER_CANCELED, ERR_SEC_AUTH_FAILED):
        return "Der Zugriff auf den Schlüsselbund wurde abgelehnt"
    return f"Schlüsselbund-Fehler {status}"


class _SystemKeychain:
    """Generisches Passwort im Anmelde-Schluesselbund (Security.framework ueber pyobjc)."""

    @staticmethod
    def _query(service: str, account: str) -> dict:
        import Security

        return {Security.kSecClass: Security.kSecClassGenericPassword,
                Security.kSecAttrService: service, Security.kSecAttrAccount: account}

    def get(self, service: str, account: str) -> bytes | None:
        import Security

        query = self._query(service, account)
        query[Security.kSecReturnData] = True
        query[Security.kSecMatchLimit] = Security.kSecMatchLimitOne
        status, data = Security.SecItemCopyMatching(query, None)
        if status == ERR_SEC_ITEM_NOT_FOUND:
            return None
        if status != ERR_SEC_SUCCESS or data is None:
            raise KeychainUnavailable(_status_text(status))
        return bytes(data)

    def add(self, service: str, account: str, value: bytes) -> bool:
        """Legt den Eintrag an. False, wenn es ihn schon gibt (dann gilt der vorhandene)."""
        import Security
        from Foundation import NSData

        attrs = self._query(service, account)
        attrs[Security.kSecValueData] = NSData.dataWithBytes_length_(value, len(value))
        attrs[Security.kSecAttrLabel] = LABEL
        attrs[Security.kSecAttrDescription] = DESCRIPTION
        attrs[Security.kSecAttrSynchronizable] = False
        status, _ = Security.SecItemAdd(attrs, None)
        if status == ERR_SEC_DUPLICATE_ITEM:
            return False
        if status != ERR_SEC_SUCCESS:
            raise KeychainUnavailable(_status_text(status))
        return True

    def delete(self, service: str, account: str) -> bool:
        import Security

        status = Security.SecItemDelete(self._query(service, account))
        if status == ERR_SEC_ITEM_NOT_FOUND:
            return False
        if status != ERR_SEC_SUCCESS:
            raise KeychainUnavailable(_status_text(status))
        return True


# Austauschbar fuer Tests (tests/conftest.py ersetzt ihn am Mac durch einen Speicher im Arbeitsspeicher):
# Tests duerfen den echten Schluesselbund so wenig anfassen wie den echten Datenordner.
_store = _SystemKeychain()
# Probelaeufe neben einer echten Installation (tools/, Abnahme) koennen einen eigenen Eintrag nehmen
_service = os.environ.get("ZEITSPUR_KEYCHAIN_SERVICE") or SERVICE
_lock = threading.Lock()
_master_cache: bytes | None = None


def master_key(*, create: bool) -> bytes | None:
    """Der Schutzschluessel aus dem Schluesselbund; mit create=True wird er beim ersten Mal angelegt."""
    global _master_cache
    with _lock:
        if _master_cache is not None:
            return _master_cache
        key = _store.get(_service, ACCOUNT)
        if key is None and create:
            fresh = secrets.token_bytes(MASTER_KEY_BYTES)
            if _store.add(_service, ACCOUNT, fresh):
                log.info("Neuer Schutzschlüssel im Schlüsselbund angelegt")
                key = fresh
            else:   # ein anderer Prozess war schneller - dessen Schluessel gilt
                key = _store.get(_service, ACCOUNT)
        if key is None:
            return None
        if len(key) != MASTER_KEY_BYTES:
            raise KeyProtectionError("Der Schutzschlüssel im Schlüsselbund hat eine unerwartete Länge")
        _master_cache = key
        return key


def protect(data: bytes, purpose: bytes) -> bytes:
    """Verschluesselt `data` fuer diesen Benutzer; `purpose` (die Zweckkennung) muss beim Entschluesseln gleich sein."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = master_key(create=True)
    nonce = secrets.token_bytes(NONCE_BYTES)
    return BLOB_MAGIC + nonce + AESGCM(key).encrypt(nonce, bytes(data), bytes(purpose))


def unprotect(blob: bytes, purpose: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    blob = bytes(blob)
    if not blob.startswith(BLOB_MAGIC) or len(blob) < len(BLOB_MAGIC) + NONCE_BYTES + 16:
        raise KeyProtectionError("Unbekanntes Format (keine mit dem Mac-Schlüsselbund geschützte Datei)")
    key = master_key(create=False)
    if key is None:
        raise KeyProtectionError("Der Schutzschlüssel fehlt im Schlüsselbund – die Datei ist so nicht lesbar")
    nonce = blob[len(BLOB_MAGIC):len(BLOB_MAGIC) + NONCE_BYTES]
    try:
        return AESGCM(key).decrypt(nonce, blob[len(BLOB_MAGIC) + NONCE_BYTES:], bytes(purpose))
    except InvalidTag:
        raise KeyProtectionError(
            "Entschlüsselung fehlgeschlagen (anderer Schutzschlüssel, falscher Zweck oder veränderte Datei)") from None
