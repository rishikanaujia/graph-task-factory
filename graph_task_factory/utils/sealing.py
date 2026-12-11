"""Sealing a secret so that only the worker can read it (SEC-2).

A connection's password is sealed with a public key the moment it arrives and
is stored only sealed. Opening it needs the private key, which only the worker
is given. The part of the product that faces the browser can therefore add
secrets and can never read one back, whatever happens to it.

What is sealed is the secret together with the id of the record it belongs to.
Opening checks that id, so a sealed secret copied onto another record opens
nothing.

These are libsodium's sealed boxes (X25519 and XSalsa20-Poly1305), through
PyNaCl. Keys travel as text: 32 bytes in URL-safe base64.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json

from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, PublicKey, SealedBox

PUBLIC_KEY_ENV = "GTF_SECRETS_PUBLIC_KEY"
PRIVATE_KEY_ENV = "GTF_SECRETS_PRIVATE_KEY"

_KEY_BYTES = 32


class SecretError(Exception):
    """A secret could not be sealed or opened. The message never holds the secret or a key."""


class SecretsNotConfigured(SecretError):
    """No key was given, so nothing can be sealed or opened."""


def _key(text: str, env: str) -> bytes:
    if not text.strip():
        raise SecretsNotConfigured(f"{env} is not set")
    try:
        raw = base64.urlsafe_b64decode(text.strip())
    except (binascii.Error, ValueError) as e:
        raise SecretError(f"{env} is not a key made by `gtf-admin new-secret-key`") from e
    if len(raw) != _KEY_BYTES:
        raise SecretError(f"{env} is not a key made by `gtf-admin new-secret-key`")
    return raw


def _text(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


def new_key_pair() -> tuple[str, str]:
    """A new pair: the public key, for whatever seals, and the private key, for the worker alone."""
    private = PrivateKey.generate()
    return _text(bytes(private.public_key)), _text(bytes(private))


def public_key_of(private_key: str) -> str:
    """The public key that goes with a private key."""
    return _text(bytes(PrivateKey(_key(private_key, PRIVATE_KEY_ENV)).public_key))


def fingerprint(public_key: str) -> str:
    """A short name for a public key, stored beside what it sealed so a later change of key can find its secrets."""
    return hashlib.sha256(_key(public_key, PUBLIC_KEY_ENV)).hexdigest()[:16]


def seal(public_key: str, belongs_to: str, secret: str) -> bytes:
    """`secret`, sealed for the record `belongs_to`. Two sealings of one secret differ."""
    box = SealedBox(PublicKey(_key(public_key, PUBLIC_KEY_ENV)))
    return box.encrypt(json.dumps({"for": belongs_to, "secret": secret}).encode())


def open_sealed(private_key: str, belongs_to: str, sealed: bytes) -> str:
    """The secret sealed for the record `belongs_to`.

    Raises `SecretError` when the key is not the one it was sealed for, when it
    has been altered, or when it was sealed for another record.
    """
    box = SealedBox(PrivateKey(_key(private_key, PRIVATE_KEY_ENV)))
    try:
        held = json.loads(box.decrypt(sealed))
    except (CryptoError, ValueError) as e:
        raise SecretError("The stored secret cannot be opened with this installation's key") from e
    if not isinstance(held, dict) or held.get("for") != belongs_to or not isinstance(held.get("secret"), str):
        raise SecretError("The stored secret belongs to another record")
    return held["secret"]
