"""Password hashes and session tokens.

A password is stored only as an Argon2id hash, made with the library's
recommended settings. A session token is 32 random bytes; the browser holds the
token and the database holds only its SHA-256 hash, so that a copy of the
database cannot be used to sign in as anybody.
"""

from __future__ import annotations

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()
# Verified against when an email address has no account, so that a sign-in for
# an unknown address takes as long as one for a known address.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """Whether `password` is the one hashed. With no stored hash, the same work is done and the answer is no."""
    try:
        _hasher.verify(stored_hash or _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return stored_hash is not None


def needs_rehash(stored_hash: str) -> bool:
    """Whether a hash was made with older settings than the library now recommends."""
    return _hasher.check_needs_rehash(stored_hash)


def new_token() -> str:
    """A session token: 32 random bytes as text safe for a cookie."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    """What is stored for a token. SHA-256 is enough: the token is random, not a password to be guessed."""
    return hashlib.sha256(token.encode()).hexdigest()
