"""Tasks through the API: the list, one task with its package, and how the graph it uses stands now."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, decisions, runs, tasks
from graph_task_factory.dal.models import AuditEntry, Connection, Task
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.graphs import PackageUnreadable
from graph_task_factory.server.tasks import table_state
from graph_task_factory.server.tests.conftest import StandInReader
from graph_task_factory.utils.package_view import TableStateView

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
START = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
JOIN = {"from_table": "orders", "from_column": "store_id", "to_table": "stores", "to_column": "store_id"}
PACKAGE = {
    "title": "Orders by store",
    "question": "Which stores took web orders?",
    "sql": "SELECT s.name FROM orders o JOIN stores s ON o.store_id = s.store_id WHERE o.channel = 'Web'",
    "dialect": "postgresql",
    "shape": "join",
    "snapshot": "s-1",
    "facets": {"joins": 1, "difficulty": "medium"},
    "columns": ["name"],
    "rows": [["High Street"], ["Dubai Mall"]],
    "total_rows": 2,
    "result_fingerprint": "abc",
    "tables": [
        {"name": "orders", "rows": 100, "checksum": "o-1", "signature": "sig-o"},
        {"name": "stores", "rows": 12, "checksum": None, "signature": "sig-s"},
    ],
    "checks": [{"name": "sql_runs", "passed": True, "detail": "It ran."}],
    "solver_runs": [{"run": 1, "provider": "ollama", "model": "small", "sql": "SELECT 1", "outcome": "matches"}],
    "advisory": [],
    "attempts": [],
    "provenance": {"author": "ollama small"},
    "outline": {
        "root": "orders",
        "tables": ["orders", "stores"],
        "joins": [JOIN],
        "filters": [{"table": "orders", "column": "channel", "value": "Web", "rows": 40}],
        "returns": {"columns": [["stores", "name"]], "function": None, "measure": None, "limit": None},
    },
}
GRAPH_JOIN = JOIN | {
    "origin": "inferred",
    "status": "proposed",
    "evidence": "name",
    "measured": "source",
    "shared": 12,
    "overlap_from": 1.0,
    "overlap_to": 1.0,
    "unique_from": False,
    "unique_to": True,
    "cardinality": "many_to_one",
    "confidence": 1.0,
    "partial": False,
    "blocked": None,
    "usable": True,
}
STATE = {
    "snapshot": "s-2",
    "tables": [
        {"name": "orders", "rows": 100, "checksum": "o-1", "signature": "sig-o"},
        {"name": "stores", "rows": 13, "checksum": None, "signature": "sig-s"},
    ],
    "joins": [GRAPH_JOIN],
}


def at(seconds: int = 0) -> datetime:
    return START + timedelta(seconds=seconds)


def a_connection(db: Db, workspace_id: uuid.UUID, name: str = "Warehouse") -> Connection:
    made = Connection(
        workspace_id=workspace_id,
        name=name,
        type="postgresql",
        host="db.example.com",
        port=5432,
        database="shop",
        account="reader",
        sealed_password=b"sealed",
        key_fingerprint="0123456789abcdef",
        created_at=at(),
        changed_at=at(),
    )
    db.add(made)
    db.commit()
    return made


def accepted(db: Db, connection: Connection, n: int) -> tuple[uuid.UUID, list[Task]]:
    """A run of the connection with `n` accepted tasks, each of another shape, a second apart."""
    run = runs.start(
        db, connection.id, uuid.uuid4(), {"count": n, "shapes": ["filter"], "max_joins": 1, "repairs": 2}, 7, None, at()
    )
    mine = runs.claim(db, run.id, at(), runs.RunPatience())
    shapes = ["filter", "join", "aggregate", "ranking"]
    proposals = [
        {"proposal": {}, "title": f"T{i}", "shape": shapes[i % 4], "difficulty": "easy" if i % 2 == 0 else "hard"}
        for i in range(n)
    ]
    runs.store_proposals(db, mine, at(), proposals, {"proposed": n})
    made = []
    for i, row in enumerate(runs.pending_tasks(db, run.id)):
        found = {"question": "Q?", "package": f"packages/{connection.id}/{run.id}/{row.id}"}
        assert tasks.record_accepted(
            db, mine, row.id, at(i), found, tables=["orders"], result_hash="abc", snapshot="s-1"
        )
        made.append(tasks.by_run_task(db, [row.id])[row.id].task)
    runs.finish(db, mine, at(n), "finished")
    db.commit()
    return run.id, made


def a_graph(db: Db, connection: Connection, decided: dict[str, Any] | None = None) -> uuid.UUID:
    build = builds.start(db, connection.id, ["orders", "stores"], None, at(), builds.BuildPatience())
    builds.finish(
        db, builds.claim(db, build.id, at()), at(1), "succeeded", snapshot="s-2", report={}, decisions=decided or {}
    )
    db.commit()
    return build.id


@pytest.fixture
def connection(db: Db, team: dict) -> Connection:
    return a_connection(db, team["workspace"].id)


@pytest.fixture
def url(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}/tasks"


def test_tasks_are_listed_by_standing_connection_shape_and_difficulty_with_counts_and_no_sql(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str
) -> None:
    """Four tasks of one connection and one of another: each filter narrows the list, the counts are the
    workspace's, and the list carries no question, SQL or result."""
    _, made = accepted(db, connection, 4)
    other = a_connection(db, team["workspace"].id, "Ledger")
    accepted(db, other, 1)
    tasks.review(db, made[0], 1, "approved", "", "", team["editor"].id, at(60))
    tasks.review(db, made[1], 1, "rejected", "trivial", "", team["owner"].id, at(61))
    db.commit()

    sign_in("viewer@example.com")
    everything = client.get(url).json()
    assert everything["total"] == 5 and everything["counts"] == {"waiting": 3, "approved": 1, "rejected": 1}
    assert [t["title"] for t in everything["tasks"]][:2] == ["T3", "T2"]
    first = next(t for t in everything["tasks"] if t["id"] == str(made[0].id))
    assert (first["standing"], first["reviewed_by"], first["revision"]) == ("approved", "Editor", 1)
    assert (first["connection_name"], first["shape"], first["difficulty"], first["tables"]) == (
        "Warehouse",
        "filter",
        "easy",
        ["orders"],
    )
    assert set(first) == {
        *("id", "connection_id", "connection_name", "run_id", "title", "shape", "difficulty", "tables"),
        *("revision", "standing", "created_at", "reviewed_at", "reviewed_by", "data", "data_checked_at"),
    }
    assert (first["data"], first["data_checked_at"]) == ("not_checked", None)

    def titles(**asked: Any) -> list[str]:
        answer = client.get(url, params=asked).json()
        assert answer["counts"] == everything["counts"]
        return [t["title"] for t in answer["tasks"] if t["connection_name"] == "Warehouse"]

    assert titles(standing="waiting") == ["T3", "T2"]
    assert titles(standing="approved") == ["T0"] and titles(standing="rejected") == ["T1"]
    assert titles(shape="join") == ["T1"] and titles(difficulty="hard") == ["T3", "T1"]
    assert titles(connection=str(connection.id)) == ["T3", "T2", "T1", "T0"]
    assert client.get(url, params={"connection": str(other.id)}).json()["total"] == 1
    assert client.get(url, params={"connection": str(uuid.uuid4())}).json()["total"] == 0
    page = client.get(url, params={"limit": 2, "offset": 1, "connection": str(connection.id)}).json()
    assert [t["title"] for t in page["tasks"]] == ["T2", "T1"] and page["total"] == 4
    assert client.get(url, params={"standing": "maybe"}).status_code == 422


def test_a_task_is_read_with_its_package_and_how_its_tables_and_joins_stand_now(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """The package's contents as the reader gave them; each table compared with the graph as built last; and
    the join as it stands. The reader is asked for the package by the three ids of its place."""
    run_id, (task,) = accepted(db, connection, 1)
    build_id = a_graph(db, connection)
    reader.answers = {"package": PACKAGE, "state": STATE}
    sign_in("viewer@example.com")
    answer = client.get(f"{url}/{task.id}")
    assert answer.status_code == 200, answer.text
    read = answer.json()
    assert (read["title"], read["standing"], read["revision"], read["snapshot"]) == ("T0", "waiting", 1, "s-1")
    assert read["result_fingerprint"] == "abc" and read["package_problem"] == "" and read["graph_problem"] == ""
    assert read["package"]["sql"] == PACKAGE["sql"] and read["package"]["rows"] == [["High Street"], ["Dubai Mall"]]
    assert read["package"]["outline"]["filters"][0]["value"] == "Web"
    assert read["rejection_reasons"] == ["sql_wrong", "question_unclear", "trivial", "reveals", "other"]
    assert read["reviews"] == []

    graph = read["graph"]
    assert graph["snapshot"] == "s-2" and graph["built_at"] is not None
    assert graph["tables"] == [
        {"name": "orders", "state": "unchanged", "detail": "Its checksum is the same."},
        {"name": "stores", "state": "changed", "detail": "It had 12 rows and has 13."},
    ]
    assert graph["joins"] == [JOIN | {"in_graph": True, "usable": True, "decision": None, "waiting": False}]

    package_asked, state_asked = reader.asked
    assert package_asked == (str(connection.id), str(run_id), "package", {"task": str(task.run_task_id), "rows": 200})
    assert state_asked == (str(connection.id), str(build_id), "state", {"table": ["orders", "stores"]})


def test_a_join_rejected_since_and_a_table_gone_from_the_graph_are_said(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, reader: StandInReader
) -> None:
    """A person rejected the task's join after it was made, and the graph no longer has one of its tables: the
    task is still returned, and says both."""
    _, (task,) = accepted(db, connection, 1)
    a_graph(db, connection)
    decisions.decide_join(
        db, connection.id, ("orders", "store_id"), ("stores", "store_id"), "rejected", team["editor"].id, at(90)
    )
    db.commit()
    reader.answers = {"package": PACKAGE, "state": STATE | {"tables": STATE["tables"][:1], "joins": []}}
    sign_in("editor@example.com")
    graph = client.get(f"{url}/{task.id}").json()["graph"]
    assert graph["tables"][1] == {"name": "stores", "state": "not_in_graph", "detail": "It is not in the graph now."}
    assert graph["joins"] == [JOIN | {"in_graph": False, "usable": None, "decision": None, "waiting": False}]

    reader.answers["state"] = STATE
    (join,) = client.get(f"{url}/{task.id}").json()["graph"]["joins"]
    assert (join["in_graph"], join["usable"], join["decision"], join["waiting"]) == (True, True, "rejected", True)


def test_a_task_whose_package_or_graph_cannot_be_read_is_still_returned_and_says_why(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """A damaged package: the record, no contents, the reason. No graph, or a graph that cannot be read: the
    package, and why nothing is compared. A reader that cannot be asked at all: 503."""
    _, (task,) = accepted(db, connection, 1)
    sign_in("viewer@example.com")
    reader.answers = {"package": PackageUnreadable("This task's package cannot be read: its result does not match.")}
    read = client.get(f"{url}/{task.id}").json()
    assert (read["title"], read["package"], read["graph"]) == ("T0", None, None)
    assert read["package_problem"] == "This task's package cannot be read: its result does not match."
    assert "nothing to compare" in read["graph_problem"]

    reader.answers = {"package": PACKAGE}
    read = client.get(f"{url}/{task.id}").json()
    assert read["package"]["title"] == "Orders by store" and read["graph"] is None
    assert read["graph_problem"] == "This connection has no graph now, so the task's tables cannot be compared."

    a_graph(db, connection)
    reader.answers["state"] = ApiError(
        409, "graph_unreadable", "This connection's graph cannot be read. Build it again."
    )
    read = client.get(f"{url}/{task.id}").json()
    assert read["graph"] is None and read["graph_problem"] == "This connection's graph cannot be read. Build it again."

    reader.answers = {
        "package": ApiError(503, "tasks_unavailable", "Tasks cannot be read just now. Try again in a moment.")
    }
    down = client.get(f"{url}/{task.id}")
    assert (down.status_code, down.json()["error"]["code"]) == (503, "tasks_unavailable")


def test_a_package_recorded_anywhere_but_under_three_ids_is_never_asked_for(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """The record is the only source of a package's place. One that is not three ids is not sent to the reader."""
    _, (task,) = accepted(db, connection, 1)
    revision = tasks.one(db, task.id).revision
    revision.package = "packages/../../etc"
    db.commit()
    sign_in("viewer@example.com")
    read = client.get(f"{url}/{task.id}").json()
    assert read["package"] is None and read["package_problem"] == "This task's package is not where a package can be."
    assert reader.asked == []


def test_a_tasks_reviews_are_returned_latest_first_with_who_made_them(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, reader: StandInReader
) -> None:
    _, (task,) = accepted(db, connection, 1)
    tasks.review(db, task, 1, "rejected", "other", "It asks for a customer's name.", team["editor"].id, at(60))
    tasks.review(db, task, 1, "approved", "", "", team["owner"].id, at(120))
    db.commit()
    reader.answers = {"package": PACKAGE}
    sign_in("viewer@example.com")
    read = client.get(f"{url}/{task.id}").json()
    assert (read["standing"], read["reviewed_by"]) == ("approved", "Owner")
    assert [(r["number"], r["decision"], r["reason"], r["note"], r["reviewed_by"]) for r in read["reviews"]] == [
        (2, "approved", "", "", "Owner"),
        (1, "rejected", "other", "It asks for a customer's name.", "Editor"),
    ]


def test_who_may_read_tasks_and_a_task_of_another_workspace_is_not_found(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, reader: StandInReader
) -> None:
    """No session: 401. Not a member: not found. A task asked for under a workspace that is not its own: not found."""
    _, (task,) = accepted(db, connection, 1)
    reader.answers = {"package": PACKAGE}
    assert [client.get(u).status_code for u in (url, f"{url}/{task.id}")] == [401, 401]
    sign_in("outsider@example.com")
    assert [client.get(u).json() for u in (url, f"{url}/{task.id}")] == [NOT_FOUND, NOT_FOUND]
    elsewhere = f"/api/workspaces/{team['other'].id}/tasks"
    assert client.get(elsewhere).json()["total"] == 0
    assert client.get(f"{elsewhere}/{task.id}").json() == NOT_FOUND
    assert reader.asked == []
    sign_in("viewer@example.com")
    assert client.get(f"{url}/{task.id}").status_code == 200
    assert client.get(f"{url}/{uuid.uuid4()}").json() == NOT_FOUND
    assert client.get(f"{url}/not-an-id").json() == NOT_FOUND


def test_a_runs_accepted_tasks_name_the_task_each_became_and_how_it_stands(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict
) -> None:
    """The run's page links an accepted task to its own page; a task that was not accepted has none."""
    run_id, (first, second) = accepted(db, connection, 2)
    tasks.review(db, first, 1, "approved", "", "", team["editor"].id, at(60))
    db.commit()
    sign_in("viewer@example.com")
    run = client.get(f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/runs/{run_id}").json()
    assert [(t["task_id"], t["review"]) for t in run["tasks"]] == [
        (str(first.id), "approved"),
        (str(second.id), "waiting"),
    ]


@pytest.mark.parametrize(
    ("then", "now", "state", "says"),
    [
        ({"rows": 5, "checksum": "a", "signature": "s"}, None, "not_in_graph", "not in the graph now"),
        (
            {"rows": 5, "checksum": "a", "signature": "s"},
            {"rows": 5, "checksum": "a", "signature": "t"},
            "changed",
            "columns",
        ),
        (
            {"rows": 5, "checksum": "a", "signature": "s"},
            {"rows": 5, "checksum": "b", "signature": "s"},
            "changed",
            "data",
        ),
        ({"rows": 5, "checksum": "a"}, {"rows": 9, "checksum": "a"}, "unchanged", "checksum is the same"),
        ({"rows": 5}, {"rows": 5, "checksum": "b"}, "unchanged", "No checksum was taken"),
        ({"rows": 5}, {"rows": 6}, "changed", "It had 5 rows and has 6."),
        ({}, {"rows": 6}, "not_known", "was not recorded"),
    ],
)
def test_a_table_is_compared_by_the_strongest_evidence_both_sides_have(
    then: dict, now: dict | None, state: str, says: str
) -> None:
    """Columns, then a checksum where both have one, then the row count, and otherwise it is not known."""
    compared = table_state(
        TableStateView(name="orders", **then), TableStateView(name="orders", **now) if now is not None else None
    )
    assert compared.state == state and says in compared.detail


def test_an_editor_reviews_a_task_and_each_review_is_kept_and_audited(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str
) -> None:
    """Rejected with a reason and a note, then approved: the latest is the standing, both are returned, and
    each has an audit entry that says how long the note was and not what it said."""
    _, (task,) = accepted(db, connection, 1)
    sign_in("editor@example.com")
    note = "It names a customer by their surname."
    rejected = client.put(
        f"{url}/{task.id}/review", json={"revision": 1, "decision": "rejected", "reason": "reveals", "note": note}
    )
    assert rejected.status_code == 200, rejected.text
    stands = rejected.json()
    assert (stands["standing"], stands["reviewed_by"]) == ("rejected", "Editor")
    assert [(r["number"], r["decision"], r["reason"], r["note"]) for r in stands["reviews"]] == [
        (1, "rejected", "reveals", note)
    ]
    approved = client.put(f"{url}/{task.id}/review", json={"revision": 1, "decision": "approved"}).json()
    assert approved["standing"] == "approved" and [r["number"] for r in approved["reviews"]] == [2, 1]
    assert client.get(url).json()["counts"] == {"waiting": 0, "approved": 1, "rejected": 0}

    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "task.reviewed").order_by(AuditEntry.at)).all()
    assert [(e.details["decision"], e.details["reason"], e.details["note_characters"]) for e in entries] == [
        ("rejected", "reveals", len(note)),
        ("approved", "", 0),
    ]
    assert all(e.details["task"] == str(task.id) and e.target == "Warehouse" for e in entries)
    assert note not in str([e.details for e in entries])


def test_a_review_that_cannot_be_recorded_is_refused_with_why_and_nothing_is_written(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str
) -> None:
    """No reason, an unknown reason, "other" with no note, a reason on an approval, a revision that is not the
    task's: each says why. A request not in the form expected is refused before that."""
    _, (task,) = accepted(db, connection, 1)
    sign_in("owner@example.com")
    for body, says in [
        ({"decision": "rejected"}, "Say why the task is rejected."),
        ({"decision": "rejected", "reason": "because"}, "Say why the task is rejected."),
        ({"decision": "rejected", "reason": "other", "note": "  "}, "Say what the other reason is."),
        ({"decision": "approved", "reason": "trivial"}, "An approval has no reason for rejecting."),
        ({"decision": "approved", "revision": 2}, "it is at revision 1"),
    ]:
        refused = client.put(f"{url}/{task.id}/review", json={"revision": 1} | body)
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_review"), body
        assert says in refused.json()["error"]["message"]
    for body in (
        {"revision": 1, "decision": "maybe"},
        {"decision": "approved"},
        {"revision": 1, "decision": "approved", "x": 1},
    ):
        assert client.put(f"{url}/{task.id}/review", json=body).json()["error"]["code"] == "invalid_request"
    assert client.get(f"{url}").json()["counts"]["waiting"] == 1
    assert db.scalar(select(AuditEntry).where(AuditEntry.action == "task.reviewed")) is None


def test_only_editors_and_owners_review_and_only_tasks_of_their_workspace(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str
) -> None:
    _, (task,) = accepted(db, connection, 1)
    review = {"revision": 1, "decision": "approved"}
    assert client.put(f"{url}/{task.id}/review", json=review).status_code == 401
    sign_in("viewer@example.com")
    assert client.put(f"{url}/{task.id}/review", json=review).status_code == 403
    sign_in("outsider@example.com")
    assert client.put(f"{url}/{task.id}/review", json=review).json() == NOT_FOUND
    elsewhere = f"/api/workspaces/{team['other'].id}/tasks/{task.id}/review"
    assert client.put(elsewhere, json=review).json() == NOT_FOUND
    assert tasks.one(db, task.id).standing == "waiting"
    sign_in("editor@example.com")
    assert client.put(f"{url}/{task.id}/review", json=review).json()["standing"] == "approved"


def test_a_task_is_downloaded_as_an_archive_and_the_download_is_audited(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """Every member may download. The reader is asked for the one package, strictly; the answer is a file to
    keep; and who downloaded which task is recorded."""
    run_id, (task,) = accepted(db, connection, 1)
    reader.answers = {"archive": b"PK-an-archive"}
    sign_in("viewer@example.com")
    answer = client.get(f"{url}/{task.id}/download")
    assert answer.status_code == 200 and answer.content == b"PK-an-archive"
    assert answer.headers["content-type"] == "application/zip"
    assert answer.headers["content-disposition"] == f'attachment; filename="task-{str(task.id)[:8]}.zip"'
    assert answer.headers["cache-control"] == "no-store"
    (asked,) = reader.asked
    item = {"connection_id": str(connection.id), "run_id": str(run_id), "task_id": str(task.run_task_id)}
    assert asked[2:] == ("archive", {"items": [item | {"id": str(task.id)}], "strict": True})
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "tasks.downloaded")).one()
    assert entry.actor == "viewer@example.com" and entry.target == "Warehouse"
    assert entry.details == {"id": str(connection.id), "tasks": 1, "bytes": 13, "task": str(task.id)}

    reader.answers = {"archive": PackageUnreadable("This task's package cannot be read: a file is missing.")}
    refused = client.get(f"{url}/{task.id}/download")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "package_unreadable")
    assert db.scalar(select(func.count()).select_from(AuditEntry).where(AuditEntry.action == "tasks.downloaded")) == 1


def test_a_connections_approved_tasks_are_downloaded_together_and_only_those(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, reader: StandInReader
) -> None:
    """Three tasks, two approved: the reader is asked for those two, not strictly. With none approved there is
    nothing to download, and nothing is asked or recorded."""
    _, made = accepted(db, connection, 3)
    download = f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/tasks/download"
    reader.answers = {"archive": b"PK-two"}
    sign_in("viewer@example.com")
    nothing = client.get(download)
    assert (nothing.status_code, nothing.json()["error"]["code"]) == (409, "nothing_to_download")
    assert reader.asked == []

    tasks.review(db, made[0], 1, "approved", "", "", None, at(60))
    tasks.review(db, made[2], 1, "approved", "", "", None, at(61))
    tasks.review(db, made[1], 1, "rejected", "trivial", "", None, at(62))
    db.commit()
    answer = client.get(download)
    assert answer.status_code == 200 and answer.content == b"PK-two"
    assert (
        answer.headers["content-disposition"] == f'attachment; filename="approved-tasks-{str(connection.id)[:8]}.zip"'
    )
    (asked,) = reader.asked
    assert asked[3]["strict"] is False
    assert {i["id"] for i in asked[3]["items"]} == {str(made[0].id), str(made[2].id)}
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "tasks.downloaded")).one()
    assert entry.details == {"id": str(connection.id), "tasks": 2, "bytes": 6}


def test_who_may_download_and_a_download_of_another_workspaces_tasks_is_not_found(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, reader: StandInReader
) -> None:
    _, (task,) = accepted(db, connection, 1)
    reader.answers = {"archive": b"PK"}
    both = [
        f"{url}/{task.id}/download",
        f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/tasks/download",
    ]
    assert [client.get(u).status_code for u in both] == [401, 401]
    sign_in("outsider@example.com")
    assert [client.get(u).json() for u in both] == [NOT_FOUND, NOT_FOUND]
    elsewhere = f"/api/workspaces/{team['other'].id}"
    assert client.get(f"{elsewhere}/tasks/{task.id}/download").json() == NOT_FOUND
    assert client.get(f"{elsewhere}/connections/{connection.id}/tasks/download").json() == NOT_FOUND
    assert reader.asked == []
