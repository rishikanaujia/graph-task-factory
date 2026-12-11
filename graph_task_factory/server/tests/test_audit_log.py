"""Reading the audit log through the API: owners only, one workspace's entries, and each way of narrowing it."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import AuditEntry
from graph_task_factory.server import audit

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}


def url(team: dict, which: str = "workspace") -> str:
    return f"/api/workspaces/{team[which].id}/audit"


def entry(db: Db, team: dict, who: str, action: str, target: str, when: str, **details: Any) -> None:
    at = datetime.fromisoformat(when).replace(tzinfo=UTC)
    audit.record(
        db, at=at, actor=team[who], action=action, workspace_id=team["workspace"].id, target=target, details=details
    )


def written(db: Db, team: dict) -> None:
    """Six entries of the workspace over three days, by two people, of five kinds; and one elsewhere."""
    entry(
        db,
        team,
        "owner",
        "member.role_changed",
        "viewer@example.com",
        "2026-12-01T09:00:00",
        **{"from": "viewer", "to": "editor"},
    )
    entry(db, team, "editor", "connection.added", "Warehouse", "2026-12-01T23:59:59")
    entry(db, team, "editor", "graph.join_decided", "Warehouse", "2026-12-02T00:00:00", decision="rejected")
    entry(db, team, "editor", "run.started", "Warehouse", "2026-12-02T12:00:00", seed=7)
    entry(db, team, "owner", "tasks.downloaded", "Warehouse", "2026-12-03T08:00:00", tasks=3)
    entry(db, team, "owner", "invitation.created", "nia@example.com", "2026-12-03T10:00:00", role="viewer")
    at = datetime(2026, 12, 2, tzinfo=UTC)
    audit.record(
        db, at=at, actor=team["outsider"], action="connection.added", workspace_id=team["other"].id, target="Theirs"
    )
    db.commit()


def actions(client: TestClient, team: dict, **asked: Any) -> list[str]:
    answer = client.get(url(team), params=asked)
    assert answer.status_code == 200, answer.text
    return [e["action"] for e in answer.json()["entries"]]


def test_an_owner_reads_the_workspaces_log_newest_first_and_no_other_workspaces(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """Each entry says when, who, what, of which kind, on what, and what was recorded with it."""
    written(db, team)
    sign_in("owner@example.com")
    page = client.get(url(team)).json()
    made_with_the_team = {"workspace.created", "member.added"}
    listed = [e for e in page["entries"] if e["action"] not in made_with_the_team]
    assert [e["action"] for e in listed] == [
        "invitation.created",
        "tasks.downloaded",
        "run.started",
        "graph.join_decided",
        "connection.added",
        "member.role_changed",
    ]
    last = listed[-1]
    assert (last["actor"], last["kind"], last["target"], last["details"]) == (
        "owner@example.com",
        "members",
        "viewer@example.com",
        {"from": "viewer", "to": "editor"},
    )
    assert last["at"].startswith("2026-12-01T09:00:00")
    assert page["total"] == len(page["entries"]) and "Theirs" not in str(page)
    assert "owner@example.com" in page["actors"] and "outsider@example.com" not in page["actors"]
    assert page["kinds"] == ["members", "connections", "graph", "runs", "evaluations", "tasks", "settings"]


def test_the_log_is_narrowed_by_kind_by_person_and_by_days_and_read_a_page_at_a_time(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """A day is the whole day in UTC: an entry in its last second is in it, one at the next midnight is not."""
    written(db, team)
    sign_in("owner@example.com")
    assert actions(client, team, kind="tasks") == ["tasks.downloaded"]
    assert actions(client, team, kind="graph") == ["graph.join_decided"]
    # The three days the entries above were written on; the team itself was made on another.
    days = {"since": "2026-12-01", "until": "2026-12-03"}
    assert actions(client, team, kind="members", **days) == ["invitation.created", "member.role_changed"]
    assert actions(client, team, actor="editor@example.com") == [
        "run.started",
        "graph.join_decided",
        "connection.added",
    ]
    assert actions(client, team, since="2026-12-01", until="2026-12-01") == ["connection.added", "member.role_changed"]
    assert actions(client, team, since="2026-12-02", until="2026-12-02") == ["run.started", "graph.join_decided"]
    assert actions(client, team, since="2026-12-03", until="2026-12-03") == ["invitation.created", "tasks.downloaded"]
    assert actions(client, team, actor="nobody@example.com") == []

    page = client.get(url(team), params=days | {"limit": 2, "offset": 2}).json()
    assert [e["action"] for e in page["entries"]] == ["run.started", "graph.join_decided"] and page["total"] == 6
    for wrong in ({"kind": "everything"}, {"since": "yesterday"}, {"limit": 0}, {"limit": 201}, {"offset": -1}):
        assert client.get(url(team), params=wrong).status_code == 422, wrong


def test_only_owners_read_the_log(client: TestClient, sign_in: Callable, db: Db, team: dict) -> None:
    """An editor and a viewer are told it needs an owner; a person outside the workspace that it is not found."""
    written(db, team)
    assert client.get(url(team)).status_code == 401
    for who in ("editor@example.com", "viewer@example.com"):
        sign_in(who)
        refused = client.get(url(team))
        assert (refused.status_code, refused.json()["error"]["code"]) == (403, "not_allowed")
        assert "Warehouse" not in refused.text
    sign_in("outsider@example.com")
    assert client.get(url(team)).json() == NOT_FOUND
    assert client.get("/api/workspaces/not-an-id/audit").json() == NOT_FOUND
    theirs = client.get(url(team, "other")).json()
    assert "Theirs" in str(theirs) and "Warehouse" not in str(theirs)


def test_reading_the_log_writes_nothing_and_no_route_changes_it(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """The log is the same after it is read, a request to change it has no route, and the database still
    refuses to alter an entry."""
    written(db, team)
    sign_in("owner@example.com")
    before = db.scalars(select(AuditEntry.id).order_by(AuditEntry.id)).all()
    assert client.get(url(team)).status_code == 200
    assert db.scalars(select(AuditEntry.id).order_by(AuditEntry.id)).all() == before
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(url(team)).status_code == 405
    try:
        with db.begin_nested():
            db.execute(text("UPDATE audit_log SET target = 'someone else'"))
    except DBAPIError:
        pass
    else:
        raise AssertionError("the database let an audit entry be changed")


def test_every_action_the_application_writes_is_of_a_kind_or_is_outside_any_workspace() -> None:
    """A new kind of entry that fits no kind would be listed and never found by narrowing: this names them all."""
    in_a_workspace = [
        *("connection.added", "connection.build_cancelled", "connection.build_started", "connection.changed"),
        *("connection.deleted", "connection.scope_set", "connection.tested"),
        *("graph.column_decided", "graph.join_decided", "graph.note_set"),
        *("invitation.accepted", "invitation.created", "invitation.withdrawn"),
        *("member.added", "member.removed", "member.role_changed"),
        *("run.cancelled", "run.carried_on", "run.started", "task.reviewed", "tasks.downloaded"),
        *("task_set.created", "task_set.changed", "task_set.deleted", "task_set.tasks_added", "task_set.task_removed"),
        *("task_set.frozen", "task_set.version_downloaded", "task_set.version_exported"),
        *("task.edit_submitted", "task.edit_withdrawn", "task.revision_restored"),
        *("tasks.check_started", "task.revalidation_submitted"),
        *("evaluation.started", "evaluation.cancelled", "evaluation.carried_on", "evaluation.downloaded"),
        *("workspace.model_settings_changed", "workspace.run_defaults_changed"),
        *("workspace.created", "workspace.personal_data_settings_changed", "workspace.cost_limit_changed"),
    ]
    assert all(audit.kind_of(action) for action in in_a_workspace)
    outside = ("user.created", "user.disabled", "user.password_set", "price.set")
    assert [audit.kind_of(a) for a in outside] == ["", "", "", ""]
    assert audit.kind_of("tasks.downloaded") == audit.kind_of("task.reviewed") == "tasks"

    # The page that shows the log has words for each of them, and can be narrowed by each kind. Found by
    # using it: actions added since the page was written were shown by their names, and one kind was not offered.
    page = (Path(__file__).resolve().parents[3] / "frontend" / "src" / "lib" / "audit.ts").read_text()
    assert [action for action in in_a_workspace if f'"{action}":' not in page] == []
    assert [kind for kind in audit.KINDS if f"\n  {kind}: " not in page] == []
