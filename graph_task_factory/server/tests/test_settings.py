"""A workspace's personal-data settings: who reads, who changes, what is refused, and what a build then uses."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, workspace_settings
from graph_task_factory.dal.models import AuditEntry, Connection, WorkspaceSettings
from graph_task_factory.utils.personal_data import DEFAULT_NAME_WORDS, PersonalDataSettings

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
COUNTS = ("has_graph", "by_name", "by_values", "by_person", "built_with_these")
CHOSEN = {
    "detect": True,
    "name_words": ["email", "nickname"],
    "by_values": False,
    "hide_names": True,
    "join_keys": False,
}


def now() -> datetime:
    return datetime.now(UTC)


@pytest.fixture
def url(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}/settings/personal-data"


def connection(db: Db, team: dict, name: str) -> Connection:
    made = Connection(
        workspace_id=team["workspace"].id,
        name=name,
        type="postgresql",
        host="db.example.com",
        port=5432,
        database="shop",
        account="reader",
        sealed_password=b"sealed",
        key_fingerprint="0123456789abcdef",
        created_at=now(),
        changed_at=now(),
    )
    db.add(made)
    db.flush()
    return made


def build(db: Db, of: Connection, report: dict) -> None:
    claimed = builds.claim(db, builds.start(db, of.id, ["orders"], None, now(), builds.BuildPatience()).id, now())
    builds.finish(db, claimed, now(), "succeeded", snapshot="s-1", report=report)
    db.commit()


def code(response) -> tuple[int, str]:  # noqa: ANN001
    return response.status_code, response.json()["error"]["code"]


def test_a_workspace_that_has_chosen_nothing_has_the_engines_defaults(
    client: TestClient, db: Db, url: str, sign_in: Callable[[str], None]
) -> None:
    """Detection on, by name and by values, a marked column may be a join key, and names are not kept from the model."""
    sign_in("viewer@example.com")
    answer = client.get(url)
    assert answer.status_code == 200
    assert answer.json() == {
        "detect": True,
        "name_words": list(DEFAULT_NAME_WORDS),
        "by_values": True,
        "hide_names": False,
        "join_keys": True,
        "default_name_words": list(DEFAULT_NAME_WORDS),
        "connections": [],
    }
    assert db.scalars(select(WorkspaceSettings)).all() == [], "reading the defaults writes nothing"


def test_an_owner_changes_the_settings_and_the_change_is_in_the_audit_log(
    client: TestClient, db: Db, url: str, team: dict, sign_in: Callable[[str], None]
) -> None:
    """Kept as chosen, with the words trimmed, lower-cased and listed once; the entry says which settings changed."""
    sign_in("owner@example.com")
    sent = CHOSEN | {"name_words": [" Email ", "NICKNAME", "email", ""]}
    answer = client.put(url, json=sent)
    assert answer.status_code == 200, answer.text
    assert {k: answer.json()[k] for k in CHOSEN} == CHOSEN
    assert answer.json()["default_name_words"] == list(DEFAULT_NAME_WORDS)
    assert workspace_settings.personal_data(db, team["workspace"].id) == PersonalDataSettings(
        detect=True, name_words=("email", "nickname"), by_values=False, hide_names=True, join_keys=False
    )
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "workspace.personal_data_settings_changed")).one()
    assert (entry.actor, entry.workspace_id) == ("owner@example.com", team["workspace"].id)
    assert entry.details["changed"] == ["by_values", "hide_names", "join_keys", "name_words"]
    assert entry.details["words"] == 2 and "nickname" not in str(entry.details)

    # Saving what is already there changes nothing and records nothing.
    client.put(url, json=CHOSEN)
    assert len(db.scalars(select(AuditEntry).where(AuditEntry.action.like("workspace.personal%"))).all()) == 1
    # Another workspace is untouched.
    assert workspace_settings.personal_data(db, team["other"].id) == PersonalDataSettings()


def test_only_an_owner_changes_them_and_only_a_member_reads_them(
    client: TestClient, db: Db, url: str, sign_in: Callable[[str], None]
) -> None:
    """An editor and a viewer are told so; someone outside is told "not found"; signed out, 401."""
    assert client.get(url).status_code == 401 and client.put(url, json=CHOSEN).status_code == 401
    for member in ("viewer@example.com", "editor@example.com"):
        sign_in(member)
        assert client.get(url).status_code == 200
        assert code(client.put(url, json=CHOSEN)) == (403, "not_allowed")
    sign_in("outsider@example.com")
    assert client.get(url).json() == NOT_FOUND and client.put(url, json=CHOSEN).json() == NOT_FOUND
    assert client.get(url.replace(url.split("/")[3], "not-an-id")).status_code == 404
    assert db.scalars(select(WorkspaceSettings)).all() == []


@pytest.mark.parametrize(
    ("change", "expected", "said"),
    [
        ({"name_words": ["e mail"]}, "invalid_settings", "'e mail' cannot be used"),
        ({"name_words": ["x"]}, "invalid_settings", "2 to 40 letters"),
        ({"name_words": ["email;drop"]}, "invalid_settings", "cannot be used"),
        ({"name_words": [f"word{i}" for i in range(101)]}, "invalid_settings", "At most 100"),
        ({"detect": "sometimes"}, "invalid_request", ""),
        ({"extra": True}, "invalid_request", ""),
    ],
)
def test_settings_that_cannot_be_used_are_refused_and_nothing_changes(
    client: TestClient, db: Db, url: str, sign_in: Callable[[str], None], change: dict, expected: str, said: str
) -> None:
    """A word with a space or punctuation, too many words, a setting that is not yes or no."""
    sign_in("owner@example.com")
    answer = client.put(url, json=CHOSEN | change)
    assert code(answer) == (422, expected) and said in answer.json()["error"]["message"]
    missing = {k: v for k, v in CHOSEN.items() if k != "join_keys"}
    assert code(client.put(url, json=missing)) == (422, "invalid_request")
    assert db.scalars(select(WorkspaceSettings)).all() == []


def test_detection_can_be_switched_off_and_the_list_of_words_emptied(
    client: TestClient, url: str, sign_in: Callable[[str], None]
) -> None:
    """Both are an owner's to choose: with no words, columns are marked by their values alone."""
    sign_in("owner@example.com")
    off = client.put(url, json=CHOSEN | {"detect": False, "name_words": []}).json()
    assert (off["detect"], off["name_words"]) == (False, [])


def test_each_connection_shows_what_its_graph_marked_and_whether_it_used_these_settings(
    client: TestClient, db: Db, url: str, team: dict, sign_in: Callable[[str], None]
) -> None:
    """Counted by the build, by name, by values and by a person; nothing is shown as zero where there is no graph."""
    built = connection(db, team, "Warehouse")
    older = connection(db, team, "Archive")
    connection(db, team, "New")
    defaults = PersonalDataSettings().as_data()
    build(
        db,
        built,
        {"personal_by_name": 3, "personal_by_values": 1, "personal_by_person": 2, "personal_data_settings": defaults},
    )
    # A graph built before settings were kept with a build: its counts are known, what it used is not.
    build(db, older, {"personal_by_name": 5, "personal_by_values": 0})
    sign_in("owner@example.com")

    shown = {c["name"]: c for c in client.get(url).json()["connections"]}
    assert list(shown) == ["Archive", "New", "Warehouse"]
    assert {
        k: shown["Warehouse"][k] for k in ("has_graph", "by_name", "by_values", "by_person", "built_with_these")
    } == {
        "has_graph": True,
        "by_name": 3,
        "by_values": 1,
        "by_person": 2,
        "built_with_these": True,
    }
    assert (shown["Archive"]["by_name"], shown["Archive"]["by_person"], shown["Archive"]["built_with_these"]) == (
        5,
        0,
        False,
    )
    assert {k: shown["New"][k] for k in COUNTS} == {
        "has_graph": False,
        "by_name": None,
        "by_values": None,
        "by_person": None,
        "built_with_these": None,
    }
    # The settings change: the graph that was built with the old ones says so.
    after = {c["name"]: c for c in client.put(url, json=CHOSEN).json()["connections"]}
    assert after["Warehouse"]["built_with_these"] is False
