"""Sealing a secret: only the private key opens it, only for the record it was sealed for."""

from __future__ import annotations

import pytest

from graph_task_factory.utils.sealing import (
    SecretError,
    SecretsNotConfigured,
    fingerprint,
    new_key_pair,
    open_sealed,
    public_key_of,
    seal,
)

SECRET = "correct horse battery staple é"


def test_what_is_sealed_opens_with_the_private_key() -> None:
    """Sealed with the public key, opened with the private key, for the same record: the secret comes back."""
    public, private = new_key_pair()
    sealed = seal(public, "connection-1", SECRET)
    assert SECRET.encode() not in sealed and b"connection-1" not in sealed
    assert open_sealed(private, "connection-1", sealed) == SECRET


def test_two_sealings_of_one_secret_differ() -> None:
    """Nothing about a stored secret says that two connections share a password."""
    public, _ = new_key_pair()
    assert seal(public, "c", SECRET) != seal(public, "c", SECRET)


def test_the_public_key_cannot_open_what_it_sealed() -> None:
    """What the API holds seals and does nothing else: used as a private key, it opens nothing."""
    public, _ = new_key_pair()
    with pytest.raises(SecretError, match="cannot be opened"):
        open_sealed(public, "c", seal(public, "c", SECRET))


def test_another_installations_key_opens_nothing() -> None:
    """A private key from a different pair is refused, and the refusal does not repeat the secret."""
    public, _ = new_key_pair()
    _, other_private = new_key_pair()
    with pytest.raises(SecretError) as raised:
        open_sealed(other_private, "c", seal(public, "c", SECRET))
    assert SECRET not in str(raised.value)


def test_a_secret_moved_to_another_record_is_refused() -> None:
    """A sealed password copied onto another connection's row does not open there."""
    public, private = new_key_pair()
    with pytest.raises(SecretError, match="belongs to another record"):
        open_sealed(private, "connection-2", seal(public, "connection-1", SECRET))


def test_an_altered_secret_is_refused() -> None:
    """One changed byte and it no longer opens."""
    public, private = new_key_pair()
    sealed = bytearray(seal(public, "c", SECRET))
    sealed[-1] ^= 1
    with pytest.raises(SecretError, match="cannot be opened"):
        open_sealed(private, "c", bytes(sealed))


@pytest.mark.parametrize("key", ["", "   "])
def test_without_a_key_nothing_is_sealed_or_opened(key: str) -> None:
    """No key is its own error, so a caller can say "secrets are not set up" and store nothing (SEC-2)."""
    with pytest.raises(SecretsNotConfigured, match="GTF_SECRETS_PUBLIC_KEY is not set"):
        seal(key, "c", SECRET)
    with pytest.raises(SecretsNotConfigured, match="GTF_SECRETS_PRIVATE_KEY is not set"):
        open_sealed(key, "c", b"x")


@pytest.mark.parametrize("key", ["not base64 !!", "c2hvcnQ=", "A" * 80])
def test_a_key_that_is_not_one_is_refused_without_being_repeated(key: str) -> None:
    """Text that is not 32 bytes of base64 is refused, and the message does not quote it."""
    with pytest.raises(SecretError) as raised:
        seal(key, "c", SECRET)
    assert key not in str(raised.value) and not isinstance(raised.value, SecretsNotConfigured)


def test_a_key_has_a_short_stable_name() -> None:
    """The fingerprint is the same each time for one key, differs between keys, and follows from the private key."""
    public, private = new_key_pair()
    other, _ = new_key_pair()
    assert fingerprint(public) == fingerprint(public) != fingerprint(other)
    assert len(fingerprint(public)) == 16
    assert public_key_of(private) == public
