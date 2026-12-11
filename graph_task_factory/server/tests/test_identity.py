"""Signing in, sessions and signing out."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import Session, SignInAttempt, User
from graph_task_factory.server import identity, people
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import NOW, ORIGIN, PASSWORD
from graph_task_factory.utils import secrets

SIGN_IN = "/api/auth/sign-in"


def test_signing_in_sets_a_cookie_and_stores_only_a_hash_of_its_token(
    client: TestClient, db: Db, person: Callable[..., User], caplog: pytest.LogCaptureFixture
) -> None:
    """The right password: the account comes back, the cookie is HttpOnly and SameSite, the token is nowhere else."""
    person("Ada@Example.com", "Ada")
    with caplog.at_level(logging.DEBUG):
        response = client.post(SIGN_IN, json={"email": "  ADA@example.com ", "password": PASSWORD})
    assert response.status_code == 200
    assert response.json() == {"user": {"id": response.json()["user"]["id"], "email": "ada@example.com", "name": "Ada"}}
    cookie = response.headers["set-cookie"]
    assert (
        cookie.startswith("gtf_session=") and "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/" in cookie
    )
    # On localhost the cookie is not marked Secure; anywhere else it is (test_settings).
    assert "Secure" not in cookie
    token = client.cookies["gtf_session"]
    (session,) = db.scalars(select(Session)).all()
    assert session.token_hash == secrets.token_hash(token) and token not in session.token_hash
    assert token not in caplog.text and PASSWORD not in caplog.text
    assert PASSWORD not in response.text and "password" not in response.text


def test_a_wrong_password_an_unknown_address_and_a_disabled_person_answer_alike(
    client: TestClient, db: Db, person: Callable[..., User]
) -> None:
    """Three different reasons, one answer, and no cookie; each is recorded as a failed attempt."""
    person("ada@example.com")
    person("gone@example.com")
    people.disable_user(db, email="gone@example.com", at=NOW)
    db.commit()
    answers = [
        client.post(SIGN_IN, json={"email": "ada@example.com", "password": "not the password at all"}),
        client.post(SIGN_IN, json={"email": "nobody@example.com", "password": PASSWORD}),
        client.post(SIGN_IN, json={"email": "gone@example.com", "password": PASSWORD}),
        client.post(SIGN_IN, json={"email": "ada@example.com", "password": "x" * 5000}),
    ]
    assert {a.status_code for a in answers} == {401}
    assert len({a.text for a in answers}) == 1 and answers[0].json()["error"]["code"] == "sign_in_failed"
    assert all("set-cookie" not in a.headers for a in answers)
    assert [a.succeeded for a in db.scalars(select(SignInAttempt))] == [False] * 4


def test_after_five_failures_the_right_password_is_refused_too(
    client: TestClient, db: Db, person: Callable[..., User]
) -> None:
    """The sixth attempt is refused without the password being looked at, and is not counted; others are unaffected."""
    person("ada@example.com")
    person("ben@example.com")
    for _ in range(5):
        assert (
            client.post(SIGN_IN, json={"email": "ada@example.com", "password": "wrong wrong wrong"}).status_code == 401
        )
    refused = client.post(SIGN_IN, json={"email": "ada@example.com", "password": PASSWORD})
    assert refused.status_code == 429 and refused.json()["error"]["code"] == "too_many_attempts"
    assert "set-cookie" not in refused.headers
    assert len(db.scalars(select(SignInAttempt)).all()) == 5
    assert client.post(SIGN_IN, json={"email": "ben@example.com", "password": PASSWORD}).status_code == 200


def test_failures_stop_counting_once_the_window_has_passed_or_after_a_success(
    db: Db, settings: Settings, person: Callable[..., User]
) -> None:
    """Four failures, a success, four more: still allowed. Five failures: refused, and allowed again 15 minutes on."""
    person("ada@example.com")

    def attempt(password: str, minutes: float) -> None:
        identity.sign_in(db, settings, "ada@example.com", password, "10.0.0.1", "", at=NOW + timedelta(minutes=minutes))

    def fails(minutes: float) -> None:
        with pytest.raises(identity.ApiError, match="do not match"):
            attempt("wrong wrong wrong", minutes)

    for i in range(4):
        fails(i * 0.1)
    attempt(PASSWORD, 1)
    for i in range(4):
        fails(2 + i * 0.1)
    attempt(PASSWORD, 3)
    for i in range(5):
        fails(4 + i * 0.1)
    with pytest.raises(identity.ApiError, match="Too many"):
        attempt(PASSWORD, 5)
    attempt(PASSWORD, 4.5 + 15)


def test_someone_elsewhere_cannot_keep_a_person_from_signing_in_with_a_few_wrong_passwords(
    db: Db, settings: Settings, person: Callable[..., User]
) -> None:
    """Five wrong passwords for a person's address, from somewhere else: that somewhere is refused for them,
    and the person, at their own address, signs in. (Counted for the email alone, those five kept the person
    out, and five more every quarter of an hour kept them out for good.)"""
    person("ada@example.com")

    def attempt(password: str, address: str, minutes: float = 0) -> object:
        at = NOW + timedelta(minutes=minutes)
        return identity.sign_in(db, settings, "ada@example.com", password, address, "", at=at)

    for _ in range(5):
        with pytest.raises(identity.ApiError, match="do not match"):
            attempt("wrong wrong wrong", "203.0.113.66")
    with pytest.raises(identity.ApiError, match="Too many"):
        attempt(PASSWORD, "203.0.113.66")
    assert attempt(PASSWORD, "198.51.100.7").user.email == "ada@example.com"
    failed = identity.recent_failures(db, "ada@example.com", "198.51.100.7", NOW - settings.attempts_window)
    assert (failed.by_this_caller, failed.from_address) == (0, 0)


def test_guessing_one_persons_password_from_many_addresses_is_stopped_for_everyone(
    db: Db, settings: Settings, person: Callable[..., User]
) -> None:
    """Four wrong passwords from each of twenty-five addresses: no address reaches its own limit, and the
    hundredth failure for the email stops every address, the person's own included, until the window passes."""
    person("ada@example.com")
    assert settings.attempts_per_email_anywhere == 100
    for place in range(25):
        for _ in range(4):
            with pytest.raises(identity.ApiError, match="do not match"):
                identity.sign_in(db, settings, "ada@example.com", "wrong wrong wrong", f"10.9.0.{place}", "", at=NOW)
    for address in ("10.9.0.99", "198.51.100.7"):
        with pytest.raises(identity.ApiError, match="Too many"):
            identity.sign_in(db, settings, "ada@example.com", PASSWORD, address, "", at=NOW)
    later = NOW + settings.attempts_window + timedelta(seconds=1)
    assert identity.sign_in(db, settings, "ada@example.com", PASSWORD, "198.51.100.7", "", at=later).user.email


def test_twenty_failures_from_one_address_refuse_that_address(
    db: Db, settings: Settings, person: Callable[..., User]
) -> None:
    """Many addresses tried from one place: that place is refused, for any account; another place is not."""
    person("ada@example.com")
    for i in range(20):
        with pytest.raises(identity.ApiError, match="do not match"):
            identity.sign_in(db, settings, f"guess{i}@example.com", "wrong wrong wrong", "10.0.0.9", "", at=NOW)
    with pytest.raises(identity.ApiError, match="Too many"):
        identity.sign_in(db, settings, "ada@example.com", PASSWORD, "10.0.0.9", "", at=NOW)
    assert (
        identity.sign_in(db, settings, "ada@example.com", PASSWORD, "10.0.0.10", "", at=NOW).user.email
        == "ada@example.com"
    )


def test_if_failures_cannot_be_counted_sign_in_is_refused(
    client: TestClient, person: Callable[..., User], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The count fails: nobody is signed in, even with the right password (fail closed)."""
    person("ada@example.com")

    def broken(*_args: object) -> tuple[int, int]:
        raise OperationalError("SELECT", {}, Exception("the table is gone"))

    monkeypatch.setattr(identity, "recent_failures", broken)
    response = client.post(SIGN_IN, json={"email": "ada@example.com", "password": PASSWORD})
    assert response.status_code == 503 and response.json()["error"]["code"] == "sign_in_unavailable"
    assert "set-cookie" not in response.headers and "table is gone" not in response.text


def test_a_session_ends_at_its_age_when_unused_and_when_its_person_is_disabled(
    db: Db, settings: Settings, person: Callable[..., User]
) -> None:
    """Good now; refused after 7 days unused; kept alive by use but refused at 30 days; refused once disabled."""
    person("ada@example.com")

    def token_at(day: float) -> str:
        return identity.sign_in(db, settings, "ada@example.com", PASSWORD, "", "", at=NOW + timedelta(days=day)).token

    def good(token: str | None, day: float) -> bool:
        return identity.session_user(db, settings, token, at=NOW + timedelta(days=day)) is not None

    idle = token_at(0)
    assert good(idle, 6.9) is True
    idle = token_at(0)
    assert not good(idle, 7.1)

    used = token_at(0)
    assert all(good(used, day) for day in (5, 10, 15, 20, 25, 29.9))
    assert not good(used, 30.1)

    assert not good(None, 0) and not good("", 0) and not good("not-a-token", 0)
    current = token_at(40)
    assert good(current, 40)
    people.disable_user(db, email="ada@example.com", at=NOW)
    db.commit()
    assert not good(current, 40) and db.scalars(select(Session)).all() == []


def test_signing_out_ends_the_session_and_is_harmless_twice(
    client: TestClient, db: Db, person: Callable[..., User], sign_in: Callable[[str], None]
) -> None:
    """After signing out the account cannot be read; the old token is good for nothing; a second sign-out is 204."""
    person("ada@example.com")
    sign_in("ada@example.com")
    token = client.cookies["gtf_session"]
    assert client.get("/api/me").status_code == 200
    assert client.post("/api/auth/sign-out").status_code == 204
    assert db.scalars(select(Session)).all() == []
    client.cookies.set("gtf_session", token)
    assert client.get("/api/me").status_code == 401
    client.cookies.clear()
    assert client.post("/api/auth/sign-out").status_code == 204


def test_a_request_that_changes_something_must_come_from_the_application(
    client: TestClient, person: Callable[..., User]
) -> None:
    """Another site's origin, or none: refused before anything is looked at. Reading needs no origin."""
    person("ada@example.com")
    body = {"email": "ada@example.com", "password": PASSWORD}
    for origin in ("https://elsewhere.example", "http://localhost:3001", ""):
        response = client.post(SIGN_IN, json=body, headers={"Origin": origin})
        assert response.status_code == 403 and response.json()["error"]["code"] == "wrong_origin"
    assert client.post(SIGN_IN, json=body, headers={"Origin": ORIGIN + "/"}).status_code == 200
    assert client.get("/api/health", headers={"Origin": "https://elsewhere.example"}).status_code == 200


def test_a_malformed_sign_in_does_not_echo_what_was_sent(client: TestClient) -> None:
    """A body in the wrong form: one error format, and the password sent is not repeated back."""
    response = client.post(SIGN_IN, json={"email": "ada@example.com", "password": "hunter2-secret", "extra": 1})
    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "invalid_request", "message": "The request is not in the form this address expects."}
    }
    assert client.post(SIGN_IN, json={"email": "ada@example.com"}).status_code == 422
