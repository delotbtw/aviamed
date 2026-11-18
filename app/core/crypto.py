"""Field encryption (AES-256-GCM with versioned keys) and keyed fingerprints for matching people."""

import base64
import hashlib
import hmac
import os
import re
import unicodedata
from datetime import date

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

NONCE_SIZE = 12
TAG_SIZE = 16

_SPACES_AND_HYPHENS = re.compile(r"[\s\-\u2010-\u2015\u2212]+")


class DecryptionError(Exception):
    """The value cannot be authenticated: altered data, unknown key version or another column's value."""


def encrypt(plaintext: str, label: str) -> str:
    """Return `v<version>:base64url(nonce || ciphertext || tag)`; `label` ("table.column") is authenticated."""
    keys = get_settings().encryption_keys
    version = max(keys)
    nonce = os.urandom(NONCE_SIZE)
    sealed = AESGCM(keys[version]).encrypt(nonce, plaintext.encode(), label.encode())
    return f"v{version}:{base64.urlsafe_b64encode(nonce + sealed).decode()}"


def decrypt(value: str, label: str) -> str:
    keys = {f"v{version}": key for version, key in get_settings().encryption_keys.items()}
    prefix, _, body = value.partition(":")
    key = keys.get(prefix)
    if key is None:
        raise DecryptionError(f"{label}: unknown key version")
    try:
        raw = base64.urlsafe_b64decode(body)
        # The decoder skips foreign characters and ignores spare bits, so only the canonical form is accepted.
        if len(raw) < NONCE_SIZE + TAG_SIZE or base64.urlsafe_b64encode(raw).decode() != body:
            raise DecryptionError(f"{label}: malformed value")
        return AESGCM(key).decrypt(raw[:NONCE_SIZE], raw[NONCE_SIZE:], label.encode()).decode()
    except (ValueError, InvalidTag):
        raise DecryptionError(f"{label}: value cannot be decrypted") from None


def identity_fingerprint(last: str, first: str, middle: str | None, birth_date: date) -> str:
    return _fingerprint(
        "identity", _normalize(last), _normalize(first), _normalize(middle or ""), birth_date.isoformat()
    )


def lab_fingerprint(code: str) -> str:
    return _fingerprint("lab", _normalize(code))


def _normalize(text: str) -> str:
    folded = unicodedata.normalize("NFC", text).casefold().replace("ё", "е")
    return _SPACES_AND_HYPHENS.sub(" ", folded).strip()


def _fingerprint(domain: str, *parts: str) -> str:
    # Normalization turns the unit separator into a space, so it cannot occur inside a part.
    message = "\x1f".join((domain, *parts)).encode()
    return hmac.new(get_settings().fingerprint_secret, message, hashlib.sha256).hexdigest()
