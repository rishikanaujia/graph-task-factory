"""Invitations through the API: made by an owner, shown once, accepted once by the address they name."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import AuditEntry, Invitation, Membership, SignInAttempt, User
from graph_task_factory.server import identity
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import ORIGIN, PASSWORD
from graph_task_factory.utils import secrets

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
UNUSABLE = {"error": {"code": "invitation_unusable", "message": "This invitation cannot be used. Ask for another."}}
NEW = {"name": "Nia New", "password": "a brand new long password"}
ANOTHER = {"email": "x@example.com", "role": "viewer"}


def base(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}"


def invited(client: TestClient, team: dict, email: str = "nia@example.com", role: str = "editor") -> dict:
    made = client.post(f"{base(team)}/invitations", json={"email": email, "role": role})
    assert made.status_code == 201, made.text
    return made.json()


def token_of(made: dict) -> str:
    return made["link"].split("#", 1)[1]


def test_an_owner_invites_an_address_and_is_given_the_link_once(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """The link holds the token after the #. The database holds only its hash, and no later answer has the link."""
    sign_in("owner@example.com")
    made = invited(client, team, " Nia@Example.com ")
    assert made["link"].startswith(f"{ORIGIN}/invitation#") and len(token_of(made)) >= 40
    assert (made["email"], made["role"], made["invited_by"], made["ended"]) == (
        "nia@example.com",
        "editor",
        "Owner",
        False,
    )
    stored = db.scalars(select(Invitation)).one()
    assert stored.token_hash == secrets.token_hash(token_of(made)) and token_of(made) not in stored.token_hash
    assert stored.expires_at - stored.created_at == timedelta(days=7)

    listed = client.get(f"{base(team)}/members")
    (waiting,) = listed.json()["invitations"]
    assert waiting["id"] == made["id"] and "link" not in waiting
    assert token_of(made) not in listed.text
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "invitation.created")).one()
    assert (entry.actor, entry.target, entry.details["role"]) == ("owner@example.com", "nia@example.com", "editor")
    assert token_of(made) not in str(entry.details)


def test_only_owners_invite_withdraw_and_see_who_is_invited(client: TestClient, sign_in: Callable, team: dict) -> None:
    """An editor and a viewer see the members and no invitation; neither makes nor withdraws one."""
    sign_in("owner@example.com")
    made = invited(client, team)
    for who in ("editor@example.com", "viewer@example.com"):
        sign_in(who)
        assert client.get(f"{base(team)}/members").json()["invitations"] == []
        assert (
            client.post(f"{base(team)}/invitations", json={"email": "x@example.com", "role": "viewer"}).status_code
            == 403
        )
        assert client.delete(f"{base(team)}/invitations/{made['id']}").status_code == 403
    sign_in("outsider@example.com")
    assert (
        client.post(f"{base(team)}/invitations", json={"email": "x@example.com", "role": "viewer"}).json() == NOT_FOUND
    )
    assert client.delete(f"{base(team)}/invitations/{made['id']}").json() == NOT_FOUND
    client.post("/api/auth/sign-out")
    assert (
        client.post(f"{base(team)}/invitations", json={"email": "x@example.com", "role": "viewer"}).status_code == 401
    )


def test_a_member_is_not_invited_and_inviting_again_replaces_the_earlier_link(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    sign_in("owner@example.com")
    already = client.post(f"{base(team)}/invitations", json={"email": "Viewer@example.com", "role": "editor"})
    assert (already.status_code, already.json()["error"]["code"]) == (409, "already_a_member")
    for wrong in ("not-an-address", "@example.com", "two words@example.com"):
        refused = client.post(f"{base(team)}/invitations", json={"email": wrong, "role": "viewer"})
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_invitation"), wrong
    assert client.post(f"{base(team)}/invitations", json={"email": "a@example.com", "role": "admin"}).status_code == 422

    first = invited(client, team)
    second = invited(client, team, role="viewer")
    assert [i["id"] for i in client.get(f"{base(team)}/members").json()["invitations"]] == [second["id"]]
    client.post("/api/auth/sign-out")
    assert client.post("/api/invitations/look", json={"token": token_of(first)}).json() == UNUSABLE
    assert client.post("/api/invitations/look", json={"token": token_of(second)}).json()["role"] == "viewer"


def test_a_person_with_no_account_accepts_makes_one_and_is_signed_in(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """Looking says what the invitation is for. Accepting makes the account with the invited address, adds the
    membership with the invited role, and starts a session. The link then cannot be used again."""
    sign_in("owner@example.com")
    made = invited(client, team)
    client.post("/api/auth/sign-out")

    shown = client.post("/api/invitations/look", json={"token": token_of(made)}).json()
    assert shown == {
        "workspace": "Analytics",
        "email": "nia@example.com",
        "role": "editor",
        "expires_at": made["expires_at"],
        "has_account": False,
    }
    accepted = client.post("/api/invitations/accept", json={"token": token_of(made), **NEW})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["workspace_id"] == str(team["workspace"].id) and accepted.json()["role"] == "editor"
    assert accepted.json()["user"]["email"] == "nia@example.com" and "password" not in accepted.text

    me = client.get("/api/me").json()
    assert me["user"]["name"] == "Nia New"
    assert [(w["name"], w["role"]) for w in me["workspaces"]] == [("Analytics", "editor")]
    assert client.post("/api/invitations/look", json={"token": token_of(made)}).json() == UNUSABLE
    assert client.post("/api/invitations/accept", json={"token": token_of(made), **NEW}).json() == UNUSABLE

    actions = [e.action for e in db.scalars(select(AuditEntry).order_by(AuditEntry.at, AuditEntry.id))]
    assert {"user.created", "member.added", "invitation.accepted"} <= set(actions)
    # The account was made by the person themselves, and is recorded so: not as made by the admin command.
    created = db.scalars(
        select(AuditEntry).where(AuditEntry.action == "user.created", AuditEntry.target == "nia@example.com")
    )
    assert created.one().actor == "nia@example.com"
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "invitation.accepted")).one()
    assert (entry.actor, entry.details) == ("nia@example.com", {"role": "editor", "account_made": True})
    sign_in("owner@example.com")
    assert client.get(f"{base(team)}/members").json()["invitations"] == []


def test_a_new_accounts_password_follows_the_rules_and_a_refusal_uses_nothing_up(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """A short password is refused, no account is made, and the invitation can still be accepted."""
    sign_in("owner@example.com")
    made = invited(client, team)
    client.post("/api/auth/sign-out")
    short = client.post("/api/invitations/accept", json={"token": token_of(made), "name": "Nia", "password": "short"})
    assert (short.status_code, short.json()["error"]["code"]) == (422, "invalid_account")
    assert "at least 12 characters" in short.json()["error"]["message"]
    assert db.scalar(select(User).where(User.email == "nia@example.com")) is None
    assert client.post("/api/invitations/accept", json={"token": token_of(made), **NEW}).status_code == 200


def test_a_person_with_an_account_signs_in_first_and_only_the_named_address_accepts(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """Not signed in: told to sign in, and no password sent here is tried. Signed in as someone else: refused.
    Signed in as the address named: a member, with the invited role."""
    sign_in("owner@example.com")
    made = invited(client, team, "outsider@example.com", "viewer")
    client.post("/api/auth/sign-out")
    assert client.post("/api/invitations/look", json={"token": token_of(made)}).json()["has_account"] is True
    first = client.post("/api/invitations/accept", json={"token": token_of(made), "name": "X", "password": PASSWORD})
    assert (first.status_code, first.json()["error"]["code"]) == (401, "sign_in_first")
    assert client.get("/api/me").status_code == 401

    sign_in("editor@example.com")
    other = client.post("/api/invitations/accept", json={"token": token_of(made)})
    assert (other.status_code, other.json()["error"]["code"]) == (403, "invitation_for_another")
    assert db.get(Membership, (team["workspace"].id, team["outsider"].id)) is None

    sign_in("outsider@example.com")
    assert client.post("/api/invitations/accept", json={"token": token_of(made)}).status_code == 200
    assert db.get(Membership, (team["workspace"].id, team["outsider"].id)).role == "viewer"
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "invitation.accepted")).one()
    assert entry.details == {"role": "viewer", "account_made": False}


def test_wrong_used_withdrawn_and_ended_invitations_all_answer_the_same(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """Nothing in the answer says which it was, to looking or to accepting."""
    sign_in("owner@example.com")
    withdrawn, ended = invited(client, team, "a@example.com"), invited(client, team, "b@example.com")
    assert client.delete(f"{base(team)}/invitations/{withdrawn['id']}").status_code == 204
    assert client.delete(f"{base(team)}/invitations/{withdrawn['id']}").json() == NOT_FOUND
    record = db.get(Invitation, ended["id"])
    record.expires_at = record.created_at - timedelta(seconds=1)
    db.commit()
    (listed,) = client.get(f"{base(team)}/members").json()["invitations"]
    assert (listed["email"], listed["ended"]) == ("b@example.com", True)
    assert (
        db.scalars(select(AuditEntry).where(AuditEntry.action == "invitation.withdrawn")).one().target
        == "a@example.com"
    )

    client.post("/api/auth/sign-out")
    for token in (token_of(withdrawn), token_of(ended), "no-such-token", "x" * 500):
        for route in ("look", "accept"):
            answer = client.post(
                f"/api/invitations/{route}", json={"token": token, **(NEW if route == "accept" else {})}
            )
            assert (answer.status_code, answer.json()) == (404, UNUSABLE), (token[:12], route)
    assert db.scalar(select(User).where(User.email.in_(["a@example.com", "b@example.com"]))) is None


def test_attempts_on_invitations_are_counted_by_address_and_refused_past_the_limit(
    client: TestClient, sign_in: Callable, db: Db, team: dict, settings: Settings
) -> None:
    """Twenty wrong tokens from one address: the next is refused before it is looked at, even a right one.
    A good invitation used from the start is not counted as a failure."""
    sign_in("owner@example.com")
    good = invited(client, team)
    client.post("/api/auth/sign-out")
    assert client.post("/api/invitations/look", json={"token": token_of(good)}).status_code == 200
    assert db.scalar(select(SignInAttempt).where(SignInAttempt.email == "an invitation")) is None
    for n in range(settings.attempts_per_address):
        assert client.post("/api/invitations/look", json={"token": f"guess-{n}"}).status_code == 404
    for body in ({"token": "guess-again"}, {"token": token_of(good)}):
        refused = client.post("/api/invitations/look", json=body)
        assert (refused.status_code, refused.json()["error"]["code"]) == (429, "too_many_attempts")
    assert client.post("/api/invitations/accept", json={"token": token_of(good), **NEW}).status_code == 429
    assert db.scalar(select(User).where(User.email == "nia@example.com")) is None
    assert (
        identity.recent_failures(
            db, "an invitation", "testclient", identity.now() - settings.attempts_window
        ).from_address
        == 20
    )


def test_a_person_already_a_member_keeps_their_role_when_an_old_invitation_is_accepted(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """Invited as a viewer, then added as an editor by other means: accepting does not lower the role."""
    sign_in("owner@example.com")
    made = invited(client, team, "outsider@example.com", "viewer")
    db.add(
        Membership(
            workspace_id=team["workspace"].id, user_id=team["outsider"].id, role="editor", created_at=identity.now()
        )
    )
    db.commit()
    sign_in("outsider@example.com")
    assert client.post("/api/invitations/accept", json={"token": token_of(made)}).status_code == 200
    assert db.get(Membership, (team["workspace"].id, team["outsider"].id)).role == "editor"
