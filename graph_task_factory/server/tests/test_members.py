"""A workspace's members through the API: who sees them, who changes them, and the owner a workspace always has."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import AuditEntry, Membership, Session
from graph_task_factory.server import admin, people
from graph_task_factory.server.access import Role
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import NOW, PASSWORD

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}


def url(team: dict, user: str | None = None) -> str:
    base = f"/api/workspaces/{team['workspace'].id}/members"
    return f"{base}/{team[user].id}" if user else base


def roles(client: TestClient, team: dict) -> dict[str, str]:
    return {m["email"]: m["role"] for m in client.get(url(team)).json()["members"]}


def test_every_member_sees_the_members_owners_first_and_which_one_they_are(
    client: TestClient, sign_in: Callable, team: dict
) -> None:
    sign_in("viewer@example.com")
    members = client.get(url(team)).json()["members"]
    assert [(m["name"], m["email"], m["role"], m["you"]) for m in members] == [
        ("Owner", "owner@example.com", "owner", False),
        ("Editor", "editor@example.com", "editor", False),
        ("Viewer", "viewer@example.com", "viewer", True),
    ]
    assert set(members[0]) == {"id", "name", "email", "role", "joined_at", "you"}


def test_an_owner_changes_a_role_and_it_is_audited(client: TestClient, sign_in: Callable, db: Db, team: dict) -> None:
    """The answer is the list as it now is. Setting the role a person already has writes nothing."""
    sign_in("owner@example.com")
    changed = client.put(url(team, "viewer"), json={"role": "editor"})
    assert changed.status_code == 200, changed.text
    assert {m["email"]: m["role"] for m in changed.json()["members"]}["viewer@example.com"] == "editor"
    assert client.put(url(team, "viewer"), json={"role": "editor"}).status_code == 200
    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "member.role_changed")).all()
    assert [(e.actor, e.target, e.details) for e in entries] == [
        ("owner@example.com", "viewer@example.com", {"from": "viewer", "to": "editor"})
    ]
    assert client.put(url(team, "viewer"), json={"role": "admin"}).json()["error"]["code"] == "invalid_request"


def test_a_workspace_always_has_an_owner(client: TestClient, sign_in: Callable, db: Db, team: dict) -> None:
    """The only owner cannot be demoted, removed or leave. With a second owner, the first can."""
    sign_in("owner@example.com")
    for refused in (client.put(url(team, "owner"), json={"role": "editor"}), client.delete(url(team, "owner"))):
        assert (refused.status_code, refused.json()["error"]["code"]) == (409, "needs_an_owner")
        assert refused.json()["error"]["message"] == "A workspace needs an owner: make someone else an owner first."
    assert roles(client, team)["owner@example.com"] == "owner"

    assert client.put(url(team, "editor"), json={"role": "owner"}).status_code == 200
    assert client.put(url(team, "owner"), json={"role": "viewer"}).status_code == 200
    # No longer an owner: this person changes nothing now.
    assert client.put(url(team, "viewer"), json={"role": "editor"}).status_code == 403
    assert roles(client, team) == {
        "editor@example.com": "owner",
        "owner@example.com": "viewer",
        "viewer@example.com": "viewer",
    }


def test_an_owner_removes_a_member_who_then_sees_nothing_of_the_workspace(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """Removal takes effect at the removed person's next request, with no session ended."""
    sign_in("owner@example.com")
    assert client.delete(url(team, "viewer")).status_code == 204
    assert "viewer@example.com" not in roles(client, team)
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "member.removed")).one()
    assert (entry.actor, entry.target, entry.details) == ("owner@example.com", "viewer@example.com", {"role": "viewer"})
    assert client.delete(url(team, "viewer")).json() == NOT_FOUND

    sign_in("viewer@example.com")
    assert client.get(url(team)).json() == NOT_FOUND
    assert client.get("/api/me").json()["workspaces"] == []


def test_any_member_may_leave_and_only_owners_remove_others(client: TestClient, sign_in: Callable, team: dict) -> None:
    sign_in("editor@example.com")
    assert client.delete(url(team, "viewer")).status_code == 403
    assert client.put(url(team, "viewer"), json={"role": "editor"}).status_code == 403
    assert client.delete(url(team, "editor")).status_code == 204
    assert client.get(url(team)).json() == NOT_FOUND
    sign_in("owner@example.com")
    assert set(roles(client, team)) == {"owner@example.com", "viewer@example.com"}


def test_a_person_who_is_not_a_member_is_not_found_and_is_never_added(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """Changing the role of someone outside the workspace does not bring them in, and does not say they exist."""
    sign_in("owner@example.com")
    for answer in (
        client.put(url(team, "outsider"), json={"role": "viewer"}),
        client.delete(url(team, "outsider")),
        client.put(f"{url(team)}/{uuid.uuid4()}", json={"role": "viewer"}),
        client.delete(f"{url(team)}/not-an-id"),
    ):
        assert answer.json() == NOT_FOUND
    assert db.get(Membership, (team["workspace"].id, team["outsider"].id)) is None

    client.post("/api/auth/sign-out")
    assert client.get(url(team)).status_code == 401
    sign_in("outsider@example.com")
    assert client.get(url(team)).json() == NOT_FOUND
    assert client.delete(url(team, "viewer")).json() == NOT_FOUND


def test_the_admin_command_sets_a_password_and_ends_the_persons_sessions(
    client: TestClient, sign_in: Callable, db: Db, team: dict, settings: Settings
) -> None:
    """For a forgotten password: the old one stops working, the new one works, and every session is ended."""
    sign_in("viewer@example.com")
    assert db.scalar(select(Session).where(Session.user_id == team["viewer"].id)) is not None
    args = admin._parser().parse_args(["set-password", "--email", "Viewer@Example.com"])
    said = admin.run(db, settings, args, password="another long enough password")
    assert said == "viewer@example.com has a new password, and their sessions are ended."
    assert client.get("/api/me").status_code == 401
    old = client.post("/api/auth/sign-in", json={"email": "viewer@example.com", "password": PASSWORD})
    assert old.status_code == 401
    new = {"email": "viewer@example.com", "password": "another long enough password"}
    assert client.post("/api/auth/sign-in", json=new).status_code == 200
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "user.password_set")).one()
    assert entry.target == "viewer@example.com" and "password" not in str(entry.details)

    short = admin._parser().parse_args(["set-password", "--email", "viewer@example.com"])
    try:
        admin.run(db, settings, short, password="short")
    except people.PeopleError as e:
        assert "at least 12 characters" in str(e)
    else:
        raise AssertionError("a short password was accepted")
    assert people.members(db, team["workspace"].id)[0][1].role == Role.OWNER.value and NOW
