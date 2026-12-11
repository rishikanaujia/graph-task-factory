"""Password hashes and session tokens."""

from __future__ import annotations

from graph_task_factory.utils import secrets


def test_a_password_is_stored_as_an_argon2id_hash_and_verified() -> None:
    """The hash is not the password, differs each time, and verifies only the password it was made from."""
    first, second = secrets.hash_password("correct horse battery"), secrets.hash_password("correct horse battery")
    assert first.startswith("$argon2id$") and "correct horse" not in first and first != second
    assert secrets.verify_password(first, "correct horse battery")
    assert not secrets.verify_password(first, "correct horse batterz")
    assert not secrets.needs_rehash(first)


def test_with_no_stored_hash_nothing_verifies() -> None:
    """An unknown account: the work is done against a dummy hash and the answer is no; a broken hash is no too."""
    assert not secrets.verify_password(None, "anything at all")
    assert not secrets.verify_password("not a hash", "anything at all")


def test_a_token_is_random_and_stored_as_a_hash() -> None:
    """Two tokens differ; a token's hash is 64 hex characters, the same each time, and is not the token."""
    a, b = secrets.new_token(), secrets.new_token()
    assert a != b and len(a) >= 43
    assert secrets.token_hash(a) == secrets.token_hash(a) != secrets.token_hash(b)
    assert len(secrets.token_hash(a)) == 64 and a not in secrets.token_hash(a)
