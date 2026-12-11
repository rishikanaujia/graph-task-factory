"""Signing up and resetting a password by a link, as the API sees it (docs/product/R16.md).

The worker decides what is sent and makes each link's token (`workers/email_links.py`); here a link is
stood in for by writing its hash and marking it sent, as the worker would.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import cost
from graph_task_factory.dal.models import AuditEntry, EmailLink, Membership, SignInAttempt, User, Workspace
from graph_task_factory.server import email_links
from graph_task_factory.server.identity import now
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import PASSWORD, SEALING_KEYS, RecordedJobs
from graph_task_factory.utils import secrets
from graph_task_factory.utils.addresses import AllowedHosts
from graph_task_factory.utils.jobs import SEND_EMAIL_LINK

NEW_PASSWORD = "a brand new long password"
UNUSABLE = {"error": {"code": "link_unusable", "message": "This link cannot be used. Ask for another."}}


@pytest.fixture
def settings() -> Settings:
    """As the conftest's, with sign-up open and links on."""
    return Settings(
        database_url="unused: the tests supply the session",
        secrets_public_key=SEALING_KEYS[0],
        allowed_hosts=AllowedHosts.parse("10.1.0.0/16"),
        sign_up=True,
        email_links=True,
        demo_account="demo@example.com",
    )


def mailed(db: Db, link: EmailLink, *, sent: bool = True) -> str:
    """Do what the worker does when it sends a link: make the token, keep its hash, mark it sent."""
    token = secrets.new_token()
    link.token_hash, link.outcome = secrets.token_hash(token), "link"
    link.claimed_at = now()
    if sent:
        link.sent_at = now()
    db.commit()
    return token


def asked(client: TestClient, db: Db, route: str, body: dict) -> EmailLink:
    answer = client.post(f"/api/auth/{route}", json=body)
    assert answer.status_code == 202, answer.text
    return db.scalars(select(EmailLink).order_by(EmailLink.created_at.desc(), EmailLink.id).limit(1)).one()


def test_the_page_is_told_what_is_offered(client: TestClient, settings: Settings) -> None:
    """Sign-up and reset as the settings say; off, their routes answer as routes that do not exist."""
    assert client.get("/api/auth/options").json() == {"demo": False, "sign_up": True, "reset": True}
    object.__setattr__(settings, "sign_up", False)
    assert client.get("/api/auth/options").json()["sign_up"] is False
    assert client.post("/api/auth/sign-up", json={"email": "a@example.com", "name": "A"}).status_code == 404
    object.__setattr__(settings, "email_links", False)
    assert client.post("/api/auth/forgot", json={"email": "a@example.com"}).status_code == 404
    assert client.post("/api/auth/link/look", json={"token": "x"}).status_code == 404


def test_asking_answers_the_same_for_every_address_and_sends_only_an_id(
    client: TestClient, db: Db, jobs: RecordedJobs, person: Callable[..., User]
) -> None:
    """An address with an account and one without get the same answer; the request is recorded with no
    token, and the worker is sent its id and nothing else."""
    person("known@example.com", "Known")
    answers = [
        client.post(route, json=body).json()
        for route, body in (
            ("/api/auth/sign-up", {"email": "known@example.com", "name": "K"}),
            ("/api/auth/sign-up", {"email": "Unknown@Example.com ", "name": "U"}),
            ("/api/auth/forgot", {"email": "known@example.com"}),
            ("/api/auth/forgot", {"email": "nobody@example.com"}),
        )
    ]
    assert len({a["message"] for a in answers}) == 1 and "60 minutes" in answers[0]["message"]
    links = db.scalars(select(EmailLink).order_by(EmailLink.created_at, EmailLink.email)).all()
    assert {(link.kind, link.email) for link in links} == {
        ("sign_up", "known@example.com"),
        ("sign_up", "unknown@example.com"),
        ("reset", "known@example.com"),
        ("reset", "nobody@example.com"),
    }
    assert all(link.token_hash is None and link.claimed_at is None for link in links)
    assert sorted(jobs.sent) == sorted((SEND_EMAIL_LINK, str(link.id)) for link in links)
    assert next(link for link in links if link.kind == "reset").name == ""


@pytest.mark.parametrize(
    ("route", "body", "code"),
    [
        ("sign-up", {"email": "not an address", "name": "A"}, "invalid_email"),
        ("sign-up", {"email": "a@example.com", "name": "A‮B"}, "invalid_name"),
        ("sign-up", {"email": "a@example.com", "name": "   "}, "invalid_name"),
        ("forgot", {"email": "@example.com"}, "invalid_email"),
    ],
)
def test_what_is_plainly_not_an_address_or_a_name_is_refused(
    client: TestClient, db: Db, route: str, body: dict, code: str
) -> None:
    """Refused before anything is recorded."""
    refused = client.post(f"/api/auth/{route}", json=body)
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, code)
    assert db.scalars(select(EmailLink)).all() == []


def test_one_callers_requests_are_limited(client: TestClient, settings: Settings) -> None:
    """Past the limit for one address, more are refused with "too many", whatever the address asked for."""
    object.__setattr__(settings, "attempts_per_address", 2)
    codes = [client.post("/api/auth/forgot", json={"email": f"p{n}@example.com"}).status_code for n in range(3)]
    assert codes == [202, 202, 429]


def test_a_request_that_cannot_be_queued_is_recorded_as_not_sent(
    client: TestClient, db: Db, jobs: RecordedJobs
) -> None:
    """The queue is down: the person is told to try again, and the request is closed, never taken up later."""
    jobs.down = True
    refused = client.post("/api/auth/forgot", json={"email": "a@example.com"})
    assert (refused.status_code, refused.json()["error"]["code"]) == (503, "links_unavailable")
    link = db.scalars(select(EmailLink)).one()
    db.refresh(link)
    assert (link.outcome, link.failure) == ("nothing", "not queued") and link.claimed_at is not None


def test_a_sign_up_link_makes_the_account_and_a_workspace_with_a_ceiling_and_signs_in(
    client: TestClient, db: Db
) -> None:
    """The person chooses a password; they own a workspace of their own whose limit and ceiling are the
    sign-up limit; they are signed in; each step is in the audit log, by them."""
    link = asked(client, db, "sign-up", {"email": "nia@example.com", "name": "Nia"})
    token = mailed(db, link)
    assert client.post("/api/auth/link/look", json={"token": token}).json()["kind"] == "sign_up"
    used = client.post("/api/auth/link/use", json={"token": token, "password": NEW_PASSWORD})
    assert used.status_code == 200, used.text
    workspace = db.get(Workspace, used.json()["workspace_id"])
    assert workspace is not None and workspace.name == "Nia's workspace"
    user = db.scalars(select(User).where(User.email == "nia@example.com")).one()
    assert db.get(Membership, (workspace.id, user.id)).role == "owner"
    assert (cost.limit_of(db, workspace.id), cost.ceiling_of(db, workspace.id)) == (1, 1)
    assert [w["role"] for w in client.get("/api/me").json()["workspaces"]] == ["owner"]
    entries = {e.action: e.actor for e in db.scalars(select(AuditEntry))}
    assert entries["user.created"] == "nia@example.com" and entries["workspace.created"] == "nia@example.com"
    again = client.post("/api/auth/link/use", json={"token": token, "password": NEW_PASSWORD})
    assert (again.status_code, again.json()) == (404, UNUSABLE)


def test_a_reset_link_sets_the_password_ends_every_session_and_signs_in(
    client: TestClient, db: Db, sign_in: Callable, person: Callable[..., User]
) -> None:
    """The old password stops working, and a session started before the reset ends."""
    person("ada@example.com", "Ada")
    sign_in("ada@example.com")
    before = client.cookies.get("gtf_session")
    link = asked(client, db, "forgot", {"email": "ada@example.com"})
    token = mailed(db, link)
    used = client.post("/api/auth/link/use", json={"token": token, "password": NEW_PASSWORD})
    assert used.status_code == 200 and used.json()["workspace_id"] is None
    assert client.get("/api/me", cookies={"gtf_session": before}).status_code == 401
    old = client.post("/api/auth/sign-in", json={"email": "ada@example.com", "password": PASSWORD})
    assert old.status_code == 401
    assert client.post("/api/auth/sign-in", json={"email": "ada@example.com", "password": NEW_PASSWORD}).is_success
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "user.password_set")).one()
    assert entry.actor == "ada@example.com"


def test_a_password_too_short_is_refused_and_the_link_kept(client: TestClient, db: Db) -> None:
    """A short password is refused with why; the link can still be used."""
    token = mailed(db, asked(client, db, "sign-up", {"email": "nia@example.com", "name": "Nia"}))
    short = client.post("/api/auth/link/use", json={"token": token, "password": "short"})
    assert (short.status_code, short.json()["error"]["code"]) == (422, "invalid_password")
    assert client.post("/api/auth/link/use", json={"token": token, "password": NEW_PASSWORD}).status_code == 200


@pytest.mark.parametrize("why", ["wrong", "not sent", "ended", "replaced", "sign-up closed"])
def test_every_link_that_cannot_be_used_answers_the_same_and_is_counted(
    client: TestClient, db: Db, settings: Settings, why: str
) -> None:
    """Wrong, never sent, past its time, replaced by a later one, or a sign-up once sign-up is closed: one
    answer, and a failed attempt counted against the caller's address."""
    link = asked(client, db, "sign-up", {"email": "nia@example.com", "name": "Nia"})
    token = mailed(db, link, sent=why != "not sent")
    if why == "wrong":
        token = secrets.new_token()
    elif why == "ended":
        link.expires_at = now() - timedelta(seconds=1)
    elif why == "replaced":
        link.replaced_at = now()
    elif why == "sign-up closed":
        object.__setattr__(settings, "sign_up", False)
    db.commit()
    for route in ("look", "use"):
        body = {"token": token} | ({"password": NEW_PASSWORD} if route == "use" else {})
        refused = client.post(f"/api/auth/link/{route}", json=body)
        assert (refused.status_code, refused.json()) == (404, UNUSABLE)
    counted = db.scalars(select(SignInAttempt).where(SignInAttempt.email == email_links.ATTEMPTS)).all()
    assert len(counted) == 2 and not any(c.succeeded for c in counted)


def test_past_the_limit_tokens_are_refused_before_being_looked_at(client: TestClient, settings: Settings) -> None:
    """Guessing tokens from one address stops at the limit for failed sign-ins from an address."""
    object.__setattr__(settings, "attempts_per_address", 3)
    codes = [client.post("/api/auth/link/look", json={"token": f"guess{n}"}).status_code for n in range(4)]
    assert codes == [404, 404, 404, 429]


def test_a_sign_up_link_is_of_no_use_once_the_address_has_an_account(
    client: TestClient, db: Db, person: Callable[..., User]
) -> None:
    """An account made for the address after the link was sent: the link cannot make another."""
    token = mailed(db, asked(client, db, "sign-up", {"email": "nia@example.com", "name": "Nia"}))
    person("nia@example.com", "Nia")
    refused = client.post("/api/auth/link/use", json={"token": token, "password": NEW_PASSWORD})
    assert (refused.status_code, refused.json()) == (404, UNUSABLE)


def test_a_reset_of_the_demo_account_or_a_disabled_one_is_refused(
    client: TestClient, db: Db, person: Callable[..., User]
) -> None:
    """Even with a link in hand, the demo account's password is never reset, nor a disabled person's."""
    for email in ("demo@example.com", "gone@example.com"):
        user = person(email, "X")
        user.disabled = email == "gone@example.com"
        db.commit()
        token = mailed(db, asked(client, db, "forgot", {"email": email}))
        refused = client.post("/api/auth/link/use", json={"token": token, "password": NEW_PASSWORD})
        assert (refused.status_code, refused.json()) == (404, UNUSABLE)


def test_no_answer_holds_a_token_or_a_hash(client: TestClient, db: Db) -> None:
    """Asking, looking and using answer with nothing of the link's token or its hash."""
    asking = client.post("/api/auth/sign-up", json={"email": "nia@example.com", "name": "Nia"})
    link = db.scalars(select(EmailLink)).one()
    token = mailed(db, link)
    looked = client.post("/api/auth/link/look", json={"token": token})
    used = client.post("/api/auth/link/use", json={"token": token, "password": NEW_PASSWORD})
    for answer in (asking, looked, used):
        assert token not in answer.text and link.token_hash not in answer.text
