"""People, workspaces and members, through the functions and through the admin command."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import AuditEntry, Membership, User
from graph_task_factory.server import admin, people
from graph_task_factory.server.access import Role
from graph_task_factory.server.settings import Settings, SettingsError
from graph_task_factory.server.tests.conftest import NOW, PASSWORD


def run(db: Db, settings: Settings, *argv: str, password: str | None = None) -> str:
    return admin.run(db, settings, admin._parser().parse_args(argv), password=password)


def audit(db: Db) -> list[tuple[str, str, str]]:
    return [
        (e.actor, e.action, e.target) for e in db.scalars(select(AuditEntry).order_by(AuditEntry.at, AuditEntry.action))
    ]


def test_the_admin_command_makes_a_person_a_workspace_and_members(db: Db, settings: Settings) -> None:
    """From nothing to a workspace with two members, each step in the audit log as made by the admin command."""
    assert "ada@example.com" in run(
        db, settings, "create-user", "--email", "Ada@Example.com", "--name", "Ada", password=PASSWORD
    )
    run(db, settings, "create-user", "--email", "ben@example.com", password=PASSWORD)
    said = run(db, settings, "create-workspace", "--name", "Analytics", "--owner", "ada@example.com")
    workspace = said.split("id ")[1].rstrip(".")
    run(db, settings, "add-member", "--workspace", workspace, "--email", "ben@example.com", "--role", "viewer")
    run(db, settings, "add-member", "--workspace", workspace, "--email", "ben@example.com", "--role", "editor")
    listed = run(db, settings, "list")
    assert "Analytics" in listed and "owner   ada@example.com" in listed and "editor  ben@example.com" in listed
    assert {(a, action) for a, action, _ in audit(db)} == {
        ("admin command", "user.created"),
        ("admin command", "workspace.created"),
        ("admin command", "member.added"),
        ("admin command", "member.role_changed"),
    }
    ada = db.scalar(select(User).where(User.email == "ada@example.com"))
    assert ada.password_hash.startswith("$argon2id$") and PASSWORD not in ada.password_hash
    assert PASSWORD not in str([e.details for e in db.scalars(select(AuditEntry))])


@pytest.mark.parametrize(
    ("email", "password", "reason"),
    [
        ("not-an-address", PASSWORD, "not an email address"),
        ("a@example.com", "short", "at least 12 characters"),
        ("taken@example.com", PASSWORD, "already an account"),
    ],
)
def test_an_account_that_cannot_be_made_says_why(
    db: Db, person: Callable[..., User], email: str, password: str, reason: str
) -> None:
    """Not an address, too short a password, an address already used. Nothing is written to the audit log."""
    person("taken@example.com")
    before = len(audit(db))
    with pytest.raises(people.PeopleError, match=reason):
        people.create_user(db, email=email, name="", password=password, min_length=12, at=NOW)
    assert len(audit(db)) == before


def test_the_last_owner_cannot_be_demoted_or_removed(db: Db, team: dict) -> None:
    """With one owner both are refused; once there is a second owner, the first can go."""
    workspace = team["workspace"].id
    with pytest.raises(people.PeopleError, match="needs an owner"):
        people.set_member(db, workspace_id=workspace, email="owner@example.com", role=Role.EDITOR, at=NOW)
    with pytest.raises(people.PeopleError, match="needs an owner"):
        people.remove_member(db, workspace_id=workspace, email="owner@example.com", at=NOW)
    people.set_member(db, workspace_id=workspace, email="editor@example.com", role=Role.OWNER, at=NOW)
    people.remove_member(db, workspace_id=workspace, email="owner@example.com", at=NOW)
    db.commit()
    roles = {m.user_id: m.role for m in db.scalars(select(Membership).where(Membership.workspace_id == workspace))}
    assert roles == {team["editor"].id: "owner", team["viewer"].id: "viewer"}
    assert ("admin command", "member.removed", "owner@example.com") in audit(db)


def test_what_does_not_exist_is_said_plainly(db: Db, team: dict) -> None:
    """An unknown person, an unknown workspace, a person who is not a member, a workspace with no name."""
    import uuid

    with pytest.raises(people.PeopleError, match="No account for nobody@example.com"):
        people.set_member(db, workspace_id=team["workspace"].id, email="nobody@example.com", role=Role.VIEWER, at=NOW)
    with pytest.raises(people.PeopleError, match="No workspace"):
        people.set_member(db, workspace_id=uuid.uuid4(), email="owner@example.com", role=Role.VIEWER, at=NOW)
    with pytest.raises(people.PeopleError, match="is not a member"):
        people.remove_member(db, workspace_id=team["workspace"].id, email="outsider@example.com", at=NOW)
    with pytest.raises(people.PeopleError, match="needs a name"):
        people.create_workspace(db, name="  ", owner_email="owner@example.com", at=NOW)


def test_the_admin_command_fails_plainly_without_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No address set: an error naming the setting, and exit 1. An address that cannot be reached does not print it."""
    monkeypatch.delenv("GTF_DATABASE_URL", raising=False)
    assert admin.main(["list"]) == admin.EXIT_FAILED
    assert "GTF_DATABASE_URL" in capsys.readouterr().err
    monkeypatch.setenv("GTF_DATABASE_URL", "postgresql+psycopg://someone:hunter2-secret@127.0.0.1:1/nowhere")
    assert admin.main(["list"]) == admin.EXIT_FAILED
    assert "hunter2-secret" not in capsys.readouterr().err


def test_settings_come_from_the_environment_and_refuse_what_cannot_be_used() -> None:
    """Defaults; values that are set; an origin that is not one; a number that is not one."""
    defaults = Settings.from_env({})
    assert (defaults.public_origin, defaults.session_days, defaults.attempts_per_email) == (
        "http://localhost:3000",
        30,
        5,
    )
    assert not defaults.secure_cookies
    assert (defaults.currency, Settings.from_env({"GTF_CURRENCY": " eur "}).currency) == ("USD", "EUR")
    live = Settings.from_env(
        {"GTF_PUBLIC_ORIGIN": "https://tasks.example.com/", "GTF_SESSION_DAYS": "3", "GTF_FORWARDED_HOPS": "1"}
    )
    assert (live.public_origin, live.session_days, live.forwarded_hops, live.secure_cookies) == (
        "https://tasks.example.com",
        3,
        1,
        True,
    )
    for bad in (
        {"GTF_PUBLIC_ORIGIN": "tasks.example.com"},
        {"GTF_PUBLIC_ORIGIN": "https://x.example/app"},
        {"GTF_SESSION_DAYS": "soon"},
        {"GTF_SESSION_DAYS": "0"},
        {"GTF_PASSWORD_MIN_LENGTH": "4"},
        {"GTF_CURRENCY": "$"},
        {"GTF_CURRENCY": "dollars and cents"},
    ):
        with pytest.raises(SettingsError):
            Settings.from_env(bad)


def test_a_pair_of_secret_keys_is_made_without_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`new-secret-key` prints the two settings, and what the first seals the second opens. A second run differs."""
    from graph_task_factory.utils import sealing

    monkeypatch.delenv("GTF_DATABASE_URL", raising=False)
    assert admin.main(["new-secret-key"]) == admin.EXIT_OK
    printed = capsys.readouterr().out
    made = dict(line.split("=", 1) for line in printed.splitlines() if not line.startswith("#"))
    assert set(made) == {sealing.PUBLIC_KEY_ENV, sealing.PRIVATE_KEY_ENV}
    sealed = sealing.seal(made[sealing.PUBLIC_KEY_ENV], "c", "a password")
    assert sealing.open_sealed(made[sealing.PRIVATE_KEY_ENV], "c", sealed) == "a password"
    admin.main(["new-secret-key"])
    assert made[sealing.PRIVATE_KEY_ENV] not in capsys.readouterr().out


def test_the_admin_command_sets_a_price_lists_the_prices_in_force_and_records_it(db: Db, settings: Settings) -> None:
    """A price is from now on, in the installation's currency, and is audited as the admin command's. One that
    is not an amount is refused."""
    assert run(db, settings, "prices").startswith("No price is set.")
    said = run(
        db, settings, "set-price", "--provider", "litellm", "--model", "big", "--sent", "2.5", "--received", "10"
    )
    assert "litellm big costs 2.50 USD for a million tokens sent and 10.00 USD for a million received" in said
    assert "keeps the price it was costed at" in said
    run(db, settings, "set-price", "--provider", "ollama", "--model", "small", "--sent", "0", "--received", "0")
    listed = run(db, settings, "prices").splitlines()
    assert listed[0].startswith("litellm big: 2.50 sent, 10.00 received (USD for a million tokens), since ")
    assert listed[1].startswith("ollama small: 0.00 sent, 0.00 received")
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "price.set").order_by(AuditEntry.at)).first()
    assert (entry.actor, entry.target, entry.workspace_id) == ("admin command", "litellm big", None)
    assert entry.details == {"sent": "2.500000", "received": "10.000000", "currency": "USD"}
    with pytest.raises(people.PeopleError, match="cannot be negative"):
        run(db, settings, "set-price", "--provider", "litellm", "--model", "big", "--sent", "-1", "--received", "1")


@pytest.mark.parametrize("name", ["Ada\nApproved by the owner", "Ada\u202eReversed", "Ad\u200ba", "Ada\x00"])
def test_a_name_with_a_line_break_or_a_mark_that_turns_text_round_is_refused(db: Db, name: str) -> None:
    """A name is shown beside what a person did; one of these could make it read as another's."""
    with pytest.raises(people.PeopleError, match="cannot hold line breaks"):
        people.create_user(db, email="ada@example.com", name=name, password=PASSWORD, min_length=12, at=NOW)
    made = people.create_user(
        db, email="ada@example.com", name="  Ada Lovelace  ", password=PASSWORD, min_length=12, at=NOW
    )
    assert made.name == "Ada Lovelace"
