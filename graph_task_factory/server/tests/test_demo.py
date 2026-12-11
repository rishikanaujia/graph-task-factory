"""The demo account, "Try the demo", and a workspace's spending ceiling (docs/product/R15.md)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import cost
from graph_task_factory.dal.models import AuditEntry, Connection, Membership, User, Workspace
from graph_task_factory.server import admin, connections, demo, people
from graph_task_factory.server.settings import Settings, SettingsError
from graph_task_factory.server.tests.conftest import NOW, SEALING_KEYS
from graph_task_factory.utils import addresses
from graph_task_factory.utils.addresses import AllowedHosts

DEMO = "demo@example.com"


@pytest.fixture
def settings() -> Settings:
    """As the conftest's, with a demo account named and the demo database's host allowed."""
    return Settings(
        database_url="unused: the tests supply the session",
        secrets_public_key=SEALING_KEYS[0],
        allowed_hosts=AllowedHosts.parse("10.1.0.0/16,demo-db"),
        demo_account=DEMO,
    )


def run(db: Db, settings: Settings, *argv: str) -> str:
    return admin.run(db, settings, admin._parser().parse_args(argv))


@pytest.fixture
def made(db: Db, settings: Settings, person: Callable[..., User]) -> Workspace:
    """The demo made as `gtf-admin make-demo` makes it, owned by a person of the installation's."""
    person("owner@example.com", "Owner")
    run(db, settings, "make-demo", "--owner", "owner@example.com")
    return db.scalars(select(Workspace).where(Workspace.name == "Demo")).one()


def test_without_a_demo_account_nothing_is_offered_and_the_route_is_not_found(
    client: TestClient, settings: Settings
) -> None:
    """With GTF_DEMO_ACCOUNT empty, the page offers no demo and the route answers as one that does not exist."""
    object.__setattr__(settings, "demo_account", "")
    assert client.get("/api/auth/options").json() == {"demo": False, "sign_up": False, "reset": False}
    refused = client.post("/api/auth/demo")
    assert (refused.status_code, refused.json()["error"]["code"]) == (404, "not_found")


def test_make_demo_makes_the_account_its_workspace_and_its_ceiling(db: Db, made: Workspace) -> None:
    """The demo account is an editor of "Demo", owned by the person named; the limit and ceiling are 1; each
    step is in the audit log; no password is printed or known."""
    user = db.scalars(select(User).where(User.email == DEMO)).one()
    roles = {
        email: role
        for email, role in db.execute(
            select(User.email, Membership.role)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.workspace_id == made.id)
        )
    }
    assert roles == {"owner@example.com": "owner", DEMO: "editor"}
    assert (cost.limit_of(db, made.id), cost.ceiling_of(db, made.id)) == (1, 1)
    assert user.password_hash.startswith("$argon2")
    actions = set(db.scalars(select(AuditEntry.action).where(AuditEntry.workspace_id == made.id)))
    assert {"workspace.created", "member.added", "workspace.cost_ceiling_changed"} <= actions


def test_make_demo_with_the_demo_database_adds_its_connection_sealed(
    db: Db, settings: Settings, person: Callable[..., User], monkeypatch: pytest.MonkeyPatch
) -> None:
    """--demo-db adds the connection to demo-db as the reader, its password sealed as any connection's is."""
    # demo-db is a name only Docker's network knows: here it stands for an address on a private network.
    checked = addresses.checked_addresses
    monkeypatch.setattr(
        connections,
        "checked_addresses",
        lambda host, port, allowed: checked(host, port, allowed, lambda h, p: ["10.1.0.9"]),
    )
    person("owner@example.com", "Owner")
    run(db, settings, "make-demo", "--owner", "owner@example.com", "--demo-db", "--limit", "2.5")
    connection = db.scalars(select(Connection)).one()
    assert (connection.host, connection.database, connection.account, connection.encrypted) == (
        "demo-db",
        "shop",
        "reader",
        False,
    )
    assert b"demo-reader" not in connection.sealed_password
    assert cost.ceiling_of(db, connection.workspace_id) == cost.amount("2.5", "")


def test_make_demo_is_refused_without_a_setting_an_owner_or_twice(
    db: Db, settings: Settings, person: Callable[..., User]
) -> None:
    """No account named, no such owner, the demo account as owner, or a second time: each is refused."""
    with pytest.raises(people.PeopleError, match="GTF_DEMO_ACCOUNT"):
        run(db, replace(settings, demo_account=""), "make-demo", "--owner", "owner@example.com")
    with pytest.raises(people.PeopleError, match="No account"):
        run(db, settings, "make-demo", "--owner", "owner@example.com")
    person("owner@example.com", "Owner")
    run(db, settings, "make-demo", "--owner", "owner@example.com")
    with pytest.raises(people.PeopleError, match="already an account"):
        run(db, settings, "make-demo", "--owner", "owner@example.com")


def test_try_the_demo_signs_in_as_the_demo_account_with_no_password(client: TestClient, made: Workspace) -> None:
    """The page is told a demo is offered; one press starts a session as the demo account, an editor there.
    Neither answer holds a password."""
    assert client.get("/api/auth/options").json()["demo"] is True
    signed = client.post("/api/auth/demo")
    assert signed.status_code == 200, signed.text
    assert signed.json()["user"]["email"] == DEMO and "password" not in signed.text.lower()
    me = client.get("/api/me").json()
    assert [(w["name"], w["role"]) for w in me["workspaces"]] == [("Demo", "editor")]


@pytest.mark.parametrize("broken", ["owner somewhere", "no ceiling", "disabled", "in no workspace", "no account"])
def test_the_demo_fails_closed(client: TestClient, db: Db, settings: Settings, made: Workspace, broken: str) -> None:
    """The demo is not offered, and its route refuses, when its account owns a workspace, is in one with no
    ceiling, is disabled, is in none, or does not exist."""
    if broken == "owner somewhere":
        people.create_workspace(db, name="Mine", owner_email=DEMO, at=NOW)
    elif broken == "no ceiling":
        cost.set_ceiling(db, made.id, None, NOW)
    elif broken == "disabled":
        people.disable_user(db, email=DEMO, at=NOW)
    elif broken == "in no workspace":
        people.remove_member(db, workspace_id=made.id, email=DEMO, at=NOW)
    else:
        object.__setattr__(settings, "demo_account", "nobody@example.com")
    db.commit()
    assert client.get("/api/auth/options").json()["demo"] is False
    refused = client.post("/api/auth/demo")
    assert (refused.status_code, refused.json()["error"]["code"]) == (503, "demo_unavailable")


def test_sessions_of_the_demo_from_one_address_are_limited(
    client: TestClient, settings: Settings, made: Workspace
) -> None:
    """Past the limit for one address, more presses are refused for the window."""
    object.__setattr__(settings, "attempts_per_address", 3)
    assert [client.post("/api/auth/demo").status_code for _ in range(4)] == [200, 200, 200, 429]


def test_the_demo_account_cannot_leave_its_workspace(client: TestClient, db: Db, made: Workspace) -> None:
    """Everyone trying the demo shares the account: it cannot take itself out."""
    client.post("/api/auth/demo")
    user = db.scalars(select(User).where(User.email == DEMO)).one()
    refused = client.delete(f"/api/workspaces/{made.id}/members/{user.id}")
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "demo_cannot_leave")
    assert db.get(Membership, (made.id, user.id)) is not None


def test_an_owner_sets_a_limit_only_under_the_ceiling_and_cannot_remove_it(
    client: TestClient, sign_in: Callable, db: Db, made: Workspace
) -> None:
    """With a ceiling, a limit above it, or none, is refused with why; one under it is taken. The cost page
    shows the ceiling."""
    sign_in("owner@example.com")
    address = f"/api/workspaces/{made.id}/cost/limit"
    for refused in (client.put(address, json={"limit": "1.01"}), client.put(address, json={"limit": None})):
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_limit")
        assert "at most 1.00" in refused.json()["error"]["message"]
    taken = client.put(address, json={"limit": "0.5"}).json()
    assert (taken["limit"], taken["ceiling"]) == ("0.50", "1.00")


def test_the_admin_command_sets_a_ceiling_lowers_a_higher_limit_and_removes_it(
    db: Db, settings: Settings, team: dict
) -> None:
    """A limit above a new ceiling, or none, becomes the ceiling; --none leaves the limit and the owner alone."""
    workspace = team["workspace"]
    cost.set_limit(db, workspace.id, "10", None, NOW)
    said = run(db, settings, "set-ceiling", "--workspace", str(workspace.id), "--amount", "3")
    assert "at most 3.00 USD; it is 3.00" in said
    assert (cost.limit_of(db, workspace.id), cost.ceiling_of(db, workspace.id)) == (3, 3)
    run(db, settings, "set-ceiling", "--workspace", str(workspace.id), "--none")
    assert (cost.limit_of(db, workspace.id), cost.ceiling_of(db, workspace.id)) == (3, None)
    cost.set_limit(db, workspace.id, None, None, NOW)
    with pytest.raises(people.PeopleError, match="No workspace"):
        run(db, settings, "set-ceiling", "--workspace", str(uuid.UUID(int=1)), "--none")


def test_the_demo_is_known_by_its_address_alone(settings: Settings) -> None:
    """Addresses are compared as they are kept: trimmed and lower-case."""
    assert demo.is_demo(settings, " Demo@Example.com ") and not demo.is_demo(settings, "owner@example.com")
    assert not demo.is_demo(replace(settings, demo_account=""), "")


def test_a_ceiling_holds_in_the_database_too(db: Db, team: dict) -> None:
    """The ledger refuses a limit over the ceiling even when asked directly."""
    workspace = team["workspace"]
    cost.set_ceiling(db, workspace.id, "2", NOW)
    with pytest.raises(cost.CostError, match="at most 2.00"):
        cost.set_limit(db, workspace.id, "2.5", None, NOW)


def test_the_settings_for_the_demo_sign_up_and_links_are_read_and_checked() -> None:
    """Off by default; sign-up needs links; a word that is not one of the choices, an amount that is not one,
    or a demo account that is not an address, is refused rather than taken for the default."""
    plain = Settings.from_env({})
    assert (plain.demo_account, plain.sign_up, plain.email_links, plain.sign_up_limit) == ("", False, False, "1")
    read = Settings.from_env(
        {
            "GTF_SIGN_UP": "open",
            "GTF_EMAIL_LINKS": "on",
            "GTF_DEMO_ACCOUNT": " Demo@Example.com",
            "GTF_SIGN_UP_LIMIT": "2",
        }
    )
    assert (read.demo_account, read.sign_up, read.email_links, read.sign_up_limit) == (
        "demo@example.com",
        True,
        True,
        "2",
    )
    for bad in (
        {"GTF_SIGN_UP": "open"},
        {"GTF_SIGN_UP": "yes", "GTF_EMAIL_LINKS": "on"},
        {"GTF_EMAIL_LINKS": "true"},
        {"GTF_SIGN_UP_LIMIT": "-1"},
        {"GTF_DEMO_ACCOUNT": "demo"},
    ):
        with pytest.raises(SettingsError):
            Settings.from_env(bad)
