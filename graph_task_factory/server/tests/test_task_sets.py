"""Task sets through the API: who makes and changes them, what may be added, and what stops a set being frozen."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, runs, tasks
from graph_task_factory.dal.models import AuditEntry, Connection, Task, TaskSet
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.graphs import PackageUnreadable
from graph_task_factory.server.tests.conftest import StandInReader
from graph_task_factory.utils.package_view import PackageCheck

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
START = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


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


def accepted(db: Db, connection: Connection, n: int, approve: bool = True) -> list[Task]:
    run = runs.start(db, connection.id, uuid.uuid4(), {"count": n}, 7, None, at())
    mine = runs.claim(db, run.id, at(), runs.RunPatience())
    proposals = [{"proposal": {}, "title": f"T{i}", "shape": "filter", "difficulty": "easy"} for i in range(n)]
    runs.store_proposals(db, mine, at(), proposals, {})
    made = []
    for i, row in enumerate(runs.pending_tasks(db, run.id)):
        found = {"question": "Q?", "package": f"packages/{connection.id}/{run.id}/{row.id}"}
        assert tasks.record_accepted(db, mine, row.id, at(i), found, tables=["t"], result_hash="h", snapshot="s")
        task = tasks.by_run_task(db, [row.id])[row.id].task
        if approve:
            tasks.review(db, task, 1, "approved", "", "", None, at(i))
        made.append(task)
    runs.finish(db, mine, at(n), "finished")
    db.commit()
    return made


@pytest.fixture
def connection(db: Db, team: dict) -> Connection:
    return a_connection(db, team["workspace"].id)


@pytest.fixture
def url(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}/task-sets"


def made(client: TestClient, url: str, connection: Connection, name: str = "Baseline", note: str = "") -> dict:
    answer = client.post(url, json={"connection_id": str(connection.id), "name": name, "note": note})
    assert answer.status_code == 201, answer.text
    return answer.json()


def test_an_editor_makes_a_set_for_a_connection_and_every_member_reads_it(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str
) -> None:
    """A new set is empty, and says that is what stops it being frozen. It is audited."""
    sign_in("editor@example.com")
    new = made(client, url, connection, "  June   baseline ", " What we measure on. ")
    assert (new["name"], new["note"], new["tasks"], new["items"]) == ("June baseline", "What we measure on.", 0, [])
    assert (new["connection_id"], new["connection_name"], new["max_tasks"]) == (str(connection.id), "Warehouse", 500)
    assert new["blockers"] == [
        {"code": "empty", "message": "The set is empty. Add approved tasks to it.", "task_ids": []}
    ]
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.created")).one()
    assert (entry.actor, entry.target, entry.details) == (
        "editor@example.com",
        "June baseline",
        {"id": new["id"], "connection": "Warehouse"},
    )
    sign_in("viewer@example.com")
    assert client.get(f"{url}/{new['id']}").json() == new
    (listed,) = client.get(url).json()["sets"]
    assert (listed["id"], listed["name"], listed["tasks"]) == (new["id"], "June baseline", 0) and "items" not in listed


def test_a_name_taken_or_missing_is_refused_and_a_set_is_renamed(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str
) -> None:
    sign_in("editor@example.com")
    first = made(client, url, connection, "First")
    made(client, url, connection, "Second")
    for body, says in [
        ({"name": "FIRST"}, "already has a task set called 'FIRST'"),
        ({"name": "   "}, "needs a name"),
        ({"name": "x" * 121}, "at most 120 characters"),
    ]:
        refused = client.post(url, json={"connection_id": str(connection.id)} | body)
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_task_set"), body
        assert says in refused.json()["error"]["message"]
    renamed = client.patch(f"{url}/{first['id']}", json={"name": "Baseline", "note": "For June."})
    assert (renamed.status_code, renamed.json()["name"], renamed.json()["note"]) == (200, "Baseline", "For June.")
    taken = client.patch(f"{url}/{first['id']}", json={"name": "second", "note": ""})
    assert taken.status_code == 422 and "already has a task set called 'second'" in taken.json()["error"]["message"]
    assert client.patch(f"{url}/{first['id']}", json={"name": "Baseline", "note": "For June."}).status_code == 200
    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.changed")).all()
    assert [(e.target, e.details["was"]) for e in entries] == [("Baseline", "First")]
    assert "For June" not in str([e.details for e in entries])


def test_only_approved_tasks_of_the_sets_connection_are_added_all_or_none(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str
) -> None:
    """A waiting task among those asked for: none is added and the refusal says how many. Then the approved
    ones go in, and the set says nothing stops it."""
    approved = accepted(db, connection, 2)
    (waiting,) = accepted(db, connection, 1, approve=False)
    (theirs,) = accepted(db, a_connection(db, team["workspace"].id, "Ledger"), 1)
    sign_in("editor@example.com")
    new = made(client, url, connection)
    tasks_url = f"{url}/{new['id']}/tasks"
    for wrong, says in [
        ([approved[0].id, waiting.id], "1 task is not approved"),
        ([approved[0].id, theirs.id], "1 task is not of this set's connection"),
        ([approved[0].id, uuid.uuid4()], "1 task is not of this set's connection"),
    ]:
        refused = client.put(tasks_url, json={"task_ids": [str(t) for t in wrong]})
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_task_set")
        assert says in refused.json()["error"]["message"]
    assert client.get(f"{url}/{new['id']}").json()["tasks"] == 0

    filled = client.put(tasks_url, json={"task_ids": [str(t.id) for t in approved]})
    assert filled.status_code == 200, filled.text
    assert [(i["title"], i["standing"]) for i in filled.json()["items"]] == [("T0", "approved"), ("T1", "approved")]
    assert filled.json()["blockers"] == [] and filled.json()["tasks"] == 2
    assert client.put(tasks_url, json={"task_ids": [str(approved[0].id)]}).json()["tasks"] == 2
    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.tasks_added")).all()
    assert [e.details["added"] for e in entries] == [2], "adding what is already there writes nothing"
    assert client.put(tasks_url, json={"task_ids": []}).status_code == 422


def test_a_set_says_which_tasks_stop_it_being_frozen(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str
) -> None:
    """Three tasks approved and added; then one is rejected in review and one goes back to waiting... which a
    review cannot do, so one is rejected and the set names it. Taken out, nothing stops the set."""
    one, two, three = accepted(db, connection, 3)
    sign_in("editor@example.com")
    new = made(client, url, connection)
    client.put(f"{url}/{new['id']}/tasks", json={"task_ids": [str(t.id) for t in (one, two, three)]})
    tasks.review(db, two, 1, "rejected", "sql_wrong", "", team["owner"].id, at(100))
    tasks.review(db, three, 1, "rejected", "trivial", "", team["owner"].id, at(101))
    db.commit()
    read = client.get(f"{url}/{new['id']}").json()
    assert [(i["title"], i["standing"]) for i in read["items"]] == [
        ("T0", "approved"),
        ("T1", "rejected"),
        ("T2", "rejected"),
    ]
    assert read["blockers"] == [
        {
            "code": "rejected_in_review",
            "message": "2 tasks were rejected in review. Take them out.",
            "task_ids": [str(two.id), str(three.id)],
        }
    ]
    after = client.delete(f"{url}/{new['id']}/tasks/{two.id}").json()
    assert after["blockers"][0]["message"] == "1 task was rejected in review. Take it out."
    assert client.delete(f"{url}/{new['id']}/tasks/{three.id}").json()["blockers"] == []
    assert client.delete(f"{url}/{new['id']}/tasks/{three.id}").json() == NOT_FOUND
    removed = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.task_removed")).all()
    assert sorted(e.details["task"] for e in removed) == sorted([str(two.id), str(three.id)])
    assert db.get(Task, two.id) is not None, "taking a task out of a set leaves the task"


def test_a_set_is_deleted_and_its_tasks_are_left(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str
) -> None:
    (task,) = accepted(db, connection, 1)
    sign_in("editor@example.com")
    new = made(client, url, connection)
    client.put(f"{url}/{new['id']}/tasks", json={"task_ids": [str(task.id)]})
    assert client.delete(f"{url}/{new['id']}").status_code == 204
    assert client.get(f"{url}/{new['id']}").json() == NOT_FOUND and client.get(url).json() == {"sets": []}
    assert db.get(Task, task.id) is not None and db.scalar(select(TaskSet)) is None
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.deleted")).one()
    assert (entry.target, entry.details["tasks"]) == ("Baseline", 1)


def test_who_may_read_and_who_may_change_a_set_and_another_workspaces_is_not_found(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str
) -> None:
    """No session: 401. Not a member: not found. A viewer reads and changes nothing. A set cannot be made for
    a connection of another workspace, nor reached under one."""
    (task,) = accepted(db, connection, 1)
    sign_in("editor@example.com")
    new = made(client, url, connection)
    one = f"{url}/{new['id']}"
    create = {"connection_id": str(connection.id), "name": "Another"}
    add = {"task_ids": [str(task.id)]}

    def changes() -> list:
        return [
            client.post(url, json=create),
            client.patch(one, json={"name": "Renamed", "note": ""}),
            client.put(f"{one}/tasks", json=add),
            client.delete(f"{one}/tasks/{task.id}"),
            client.delete(one),
        ]

    client.post("/api/auth/sign-out")
    assert [client.get(u).status_code for u in (url, one)] == [401, 401]
    assert [r.status_code for r in changes()] == [401] * 5
    sign_in("outsider@example.com")
    assert [client.get(u).json() for u in (url, one)] == [NOT_FOUND, NOT_FOUND]
    assert [r.json() for r in changes()] == [NOT_FOUND] * 5
    elsewhere = f"/api/workspaces/{team['other'].id}/task-sets"
    assert client.get(f"{elsewhere}/{new['id']}").json() == NOT_FOUND
    assert client.post(elsewhere, json=create).json() == NOT_FOUND, "a connection of another workspace"
    sign_in("viewer@example.com")
    assert [client.get(u).status_code for u in (url, one)] == [200, 200]
    assert [r.status_code for r in changes()] == [403] * 5
    assert client.get(one).json()["name"] == "Baseline" and client.get(f"{url}/not-an-id").json() == NOT_FOUND


TABLES = [{"name": "orders", "rows": 100, "checksum": "o-1", "signature": "sig"}]
STATE = {"snapshot": "s-2", "tables": TABLES, "joins": []}


def checks_for(reader: StandInReader, **problems: str) -> None:
    """Have the reader answer for every package asked about: readable, with a hash of its own, unless named."""

    def answer(items: list) -> list[PackageCheck]:
        return [
            PackageCheck(id=i.id, problem=problems[str(i.id)])
            if str(i.id) in problems
            else PackageCheck(id=i.id, result_fingerprint="h", content_fingerprint="c", tables=TABLES)
            for i in items
        ]

    reader.answers["check"] = answer


def a_graph(db: Db, connection: Connection) -> None:
    build = builds.start(db, connection.id, ["orders"], None, at(), builds.BuildPatience())
    builds.finish(db, builds.claim(db, build.id, at()), at(1), "succeeded", snapshot="s-2", report={}, decisions={})
    db.commit()


def a_set_of(client: TestClient, url: str, connection: Connection, held: list[Task]) -> str:
    new = made(client, url, connection)
    assert client.put(f"{url}/{new['id']}/tasks", json={"task_ids": [str(t.id) for t in held]}).status_code == 200
    return f"{url}/{new['id']}"


def test_an_editor_freezes_a_set_into_a_version_that_lists_its_tasks_in_order(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """Version 1 holds each task's revision and result hash, in the set's order, with a fingerprint. The set
    then lists it, and the freeze is audited."""
    one, two = accepted(db, connection, 2)
    a_graph(db, connection)
    checks_for(reader)
    reader.answers["state"] = STATE
    sign_in("editor@example.com")
    one_set = a_set_of(client, url, connection, [two, one])
    frozen = client.post(f"{one_set}/freeze", json={"note": " The first cut. "})
    assert frozen.status_code == 201, frozen.text
    version = frozen.json()
    assert (version["number"], version["note"], version["tasks"], version["frozen_by"]) == (
        1,
        "The first cut.",
        2,
        "Editor",
    )
    assert (version["set_name"], version["set_name_now"], version["connection_name"]) == (
        "Baseline",
        "Baseline",
        "Warehouse",
    )
    assert [
        (i["place"], i["title"], i["revision"], i["result_fingerprint"], i["data_state"]) for i in version["items"]
    ] == [
        (1, "T1", 1, "h", "unchanged"),
        (2, "T0", 1, "h", "unchanged"),
    ]
    assert len(version["fingerprint"]) == 64 and all(i["standing_now"] == "approved" for i in version["items"])

    read = client.get(one_set).json()
    assert read["latest_version"] == 1 and [v["number"] for v in read["versions"]] == [1]
    assert read["versions"][0]["fingerprint"] == version["fingerprint"]
    assert client.get(url).json()["sets"][0]["latest_version"] == 1
    assert client.get(f"{one_set}/versions/1").json() == version
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.frozen")).one()
    assert (entry.actor, entry.target) == ("editor@example.com", "Baseline")
    assert (entry.details["version"], entry.details["tasks"], entry.details["fingerprint"]) == (
        1,
        2,
        version["fingerprint"],
    )


def test_freezing_is_refused_with_which_tasks_and_why_and_makes_no_version(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, reader: StandInReader
) -> None:
    """An empty set; a task since rejected in review; a package that cannot be read; a package that is not as
    it was when the task was accepted. Each refusal says what to do."""
    one, two = accepted(db, connection, 2)
    sign_in("editor@example.com")
    empty = made(client, url, connection, "Empty")
    refused = client.post(f"{url}/{empty['id']}/freeze", json={})
    assert (refused.status_code, refused.json()["error"]) == (
        409,
        {"code": "cannot_freeze", "message": "The set is empty. Add approved tasks to it."},
    )
    assert reader.asked == [], "a set that cannot be frozen as it stands is not looked at further"

    one_set = a_set_of(client, url, connection, [one, two])
    checks_for(reader, **{str(two.id): "Its package cannot be read: a file is missing."})
    unreadable = client.post(f"{one_set}/freeze", json={})
    assert unreadable.status_code == 409
    assert unreadable.json()["error"]["message"] == "1 task's package cannot be read. Take it out, then freeze."

    reader.answers["check"] = lambda items: [PackageCheck(id=i.id, result_fingerprint="another") for i in items]
    changed = client.post(f"{one_set}/freeze", json={})
    assert changed.json()["error"]["message"] == "The packages of 2 tasks cannot be read. Take them out, then freeze."

    checks_for(reader)
    tasks.review(db, two, 1, "rejected", "sql_wrong", "", team["owner"].id, at(100))
    db.commit()
    rejected = client.post(f"{one_set}/freeze", json={})
    assert rejected.json()["error"]["message"] == "1 task was rejected in review. Take it out."
    assert client.get(one_set).json()["versions"] == []
    assert db.scalar(select(AuditEntry).where(AuditEntry.action == "task_set.frozen")) is None


def test_a_set_is_checked_before_freezing_and_changed_data_does_not_stop_it(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """The check says, for each task, whether its package can be read and whether its tables have changed as
    far as the graph knows. A task with changed data is still frozen, and the version records that it was."""
    one, two = accepted(db, connection, 2)
    a_graph(db, connection)
    sign_in("editor@example.com")
    one_set = a_set_of(client, url, connection, [one, two])

    def answer(items: list) -> list[PackageCheck]:
        moved = [{"name": "orders", "rows": 90, "checksum": "o-0", "signature": "sig"}]
        return [
            PackageCheck(
                id=i.id, result_fingerprint="h", content_fingerprint="c", tables=moved if i.id == two.id else TABLES
            )
            for i in items
        ]

    reader.answers = {"check": answer, "state": STATE}
    checked = client.get(f"{one_set}/check").json()
    assert checked["graph_built_at"] is not None
    assert [(c["readable"], c["data_state"], c["detail"]) for c in checked["tasks"]] == [
        (True, "unchanged", ""),
        (True, "changed", "orders: Its data has changed."),
    ]
    frozen = client.post(f"{one_set}/freeze", json={})
    assert frozen.status_code == 201
    assert [i["data_state"] for i in frozen.json()["items"]] == ["unchanged", "changed"]

    # With no graph that can be read, what has changed is not known, and is said so: it is not said to be unchanged.
    reader.answers["state"] = ApiError(503, "graph_unavailable", "The graph cannot be read just now.")
    assert [c["data_state"] for c in client.get(f"{one_set}/check").json()["tasks"]] == ["not_known", "not_known"]
    reader.answers["check"] = ApiError(503, "tasks_unavailable", "Tasks cannot be read just now.")
    assert (
        client.get(f"{one_set}/check").status_code == 503
        and client.post(f"{one_set}/freeze", json={}).status_code == 503
    )


def test_a_version_is_as_it_was_after_its_set_changes_and_says_what_has_happened_to_its_tasks(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, reader: StandInReader
) -> None:
    """A task is rejected in review and taken out, the set is renamed and frozen again as version 2. Version 1
    still lists both tasks under the name it was frozen with, and marks the one since rejected."""
    one, two = accepted(db, connection, 2)
    checks_for(reader)
    sign_in("editor@example.com")
    one_set = a_set_of(client, url, connection, [one, two])
    first = client.post(f"{one_set}/freeze", json={}).json()
    tasks.review(db, two, 1, "rejected", "sql_wrong", "", team["owner"].id, at(100))
    db.commit()
    client.delete(f"{one_set}/tasks/{two.id}")
    client.patch(one_set, json={"name": "Renamed", "note": ""})
    second = client.post(f"{one_set}/freeze", json={"note": "Without the wrong one."}).json()
    assert (second["number"], second["tasks"], second["set_name"]) == (2, 1, "Renamed")
    assert second["fingerprint"] != first["fingerprint"]

    again = client.get(f"{one_set}/versions/1").json()
    assert (again["fingerprint"], again["tasks"], again["set_name"], again["set_name_now"]) == (
        first["fingerprint"],
        2,
        "Baseline",
        "Renamed",
    )
    assert [(i["title"], i["standing_now"]) for i in again["items"]] == [("T0", "approved"), ("T1", "rejected")]
    assert [v["number"] for v in client.get(one_set).json()["versions"]] == [2, 1]
    for missing in ("3", "0", "one", "999999999999"):
        assert client.get(f"{one_set}/versions/{missing}").json() == NOT_FOUND


def test_a_version_is_downloaded_whole_with_what_it_is_and_the_download_is_audited(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """The reader is asked for the version's tasks in order, each with the hash the version recorded and its
    revision, and with what the version says of itself. A package that is not as recorded fails the download."""
    one, two = accepted(db, connection, 2)
    checks_for(reader)
    sign_in("editor@example.com")
    one_set = a_set_of(client, url, connection, [two, one])
    version = client.post(f"{one_set}/freeze", json={"note": "June."}).json()
    reader.asked.clear()
    reader.answers["archive"] = b"PK-a-version"

    sign_in("viewer@example.com")
    answer = client.get(f"{one_set}/versions/1/download")
    assert answer.status_code == 200 and answer.content == b"PK-a-version"
    assert answer.headers["content-disposition"] == 'attachment; filename="baseline-v1.zip"'
    (asked,) = reader.asked
    assert asked[2] == "archive" and asked[3]["strict"] is True
    assert [(i["id"], i["expected"], i["revision"]) for i in asked[3]["items"]] == [
        # What each package is checked against is the hash of its question, SQL and result together.
        (str(two.id), "c", 1),
        (str(one.id), "c", 1),
    ]
    said = asked[3]["manifest"]
    assert (said["task_set"], said["version"], said["note"], said["fingerprint"], said["frozen_by"]) == (
        "Baseline",
        1,
        "June.",
        version["fingerprint"],
        "Editor",
    )
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.version_downloaded")).one()
    assert (entry.actor, entry.details["version"], entry.details["tasks"], entry.details["bytes"]) == (
        "viewer@example.com",
        1,
        2,
        12,
    )

    reader.answers["archive"] = PackageUnreadable("A task's package is not as this version recorded it.")
    refused = client.get(f"{one_set}/versions/1/download")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "version_incomplete")
    assert "is not as this version recorded it" in refused.json()["error"]["message"]
    assert len(db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.version_downloaded")).all()) == 1


def test_a_set_with_a_version_is_not_deleted_and_only_editors_freeze(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, reader: StandInReader
) -> None:
    """A viewer reads a version and downloads it and freezes nothing. A set that was frozen is kept."""
    (one,) = accepted(db, connection, 1)
    checks_for(reader)
    reader.answers["archive"] = b"PK"
    sign_in("viewer@example.com")
    sign_in("editor@example.com")
    one_set = a_set_of(client, url, connection, [one])
    sign_in("viewer@example.com")
    assert client.post(f"{one_set}/freeze", json={}).status_code == 403
    sign_in("editor@example.com")
    assert client.post(f"{one_set}/freeze", json={}).status_code == 201
    kept = client.delete(one_set)
    assert (kept.status_code, kept.json()["error"]["code"]) == (409, "has_versions")
    assert "It can be renamed and emptied, not deleted." in kept.json()["error"]["message"]
    assert client.get(one_set).status_code == 200
    assert db.scalar(select(AuditEntry).where(AuditEntry.action == "task_set.deleted")) is None

    sign_in("viewer@example.com")
    assert [client.get(f"{one_set}/versions/1{more}").status_code for more in ("", "/download")] == [200, 200]
    sign_in("outsider@example.com")
    for path in ("/versions/1", "/versions/1/download", "/check"):
        assert client.get(f"{one_set}{path}").json() == NOT_FOUND
    assert client.post(f"{one_set}/freeze", json={}).json() == NOT_FOUND
    elsewhere = f"/api/workspaces/{team['other'].id}/task-sets/{one_set.rsplit('/', 1)[1]}/versions/1"
    assert client.get(elsewhere).json() == NOT_FOUND


def test_a_task_says_which_sets_it_is_in(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """Read in full, a task names the sets that hold it now; taken out of one, it no longer names it."""
    (one,) = accepted(db, connection, 1)
    reader.answers["package"] = PackageUnreadable("Not needed here.")
    sign_in("editor@example.com")
    first = a_set_of(client, url, connection, [one])
    second = made(client, url, connection, "Another")
    client.put(f"{url}/{second['id']}/tasks", json={"task_ids": [str(one.id)]})
    task_url = f"{url.rsplit('/', 1)[0]}/tasks/{one.id}"
    assert [s["name"] for s in client.get(task_url).json()["sets"]] == ["Another", "Baseline"]
    client.delete(f"{first}/tasks/{one.id}")
    assert client.get(task_url).json()["sets"] == [{"id": second["id"], "name": "Another"}]


def frozen_for_export(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> tuple[str, dict, list[Task]]:
    """A version of two tasks, with the reader ready to answer an export."""
    held = accepted(db, connection, 2)
    checks_for(reader)
    sign_in("editor@example.com")
    one_set = a_set_of(client, url, connection, held)
    version = client.post(f"{one_set}/freeze", json={"note": "A note about Dublin."}).json()
    reader.asked.clear()
    reader.answers["export"] = b"PK-records"
    return one_set, version, held


def test_a_version_is_exported_as_records_and_the_export_names_no_person_and_no_connection(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """The reader is asked for the version's tasks in order, each with the hash it must have; the export says
    which version it is and nothing of who froze it, its note or the connection. It is audited."""
    one_set, version, held = frozen_for_export(client, sign_in, db, connection, url, reader)
    a_graph(db, connection)
    sign_in("viewer@example.com")
    answer = client.get(f"{one_set}/versions/1/export")
    assert answer.status_code == 200 and answer.content == b"PK-records"
    assert answer.headers["content-disposition"] == 'attachment; filename="baseline-v1-records.zip"'
    assert answer.headers["cache-control"] == "no-store"
    (asked,) = reader.asked
    wanted = asked[3]
    assert asked[2] == "export" and (wanted["format"], wanted["sql"], wanted["results"]) == ("records", True, True)
    assert wanted["db_id"] == "shop", "the database's own name, when none is given"
    assert [(i["id"], i["expected"], i["revision"]) for i in wanted["items"]] == [(str(t.id), "c", 1) for t in held]
    graph = builds.current(db, [connection.id])[connection.id]
    assert (wanted["build_id"], wanted["hide_personal_names"]) == (str(graph.id), False)
    source = wanted["source"]
    assert (source["set"], source["version"], source["fingerprint"], source["approved_in_review"]) == (
        "Baseline",
        1,
        version["fingerprint"],
        True,
    )
    said = str(source)
    assert "Editor" not in said and "Dublin" not in said and "Warehouse" not in said and "frozen_by" not in source
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.version_exported")).one()
    assert entry.actor == "viewer@example.com"
    # The audit entry stays in the workspace, so it names the connection; the export does not.
    assert entry.details | {"id": None, "task_set": None} == {
        "id": None,
        "task_set": None,
        "connection": "Warehouse",
        "version": 1,
        "tasks": 2,
        "bytes": 10,
        "format": "records",
        "db_id": "shop",
        "left_out": [],
    }


def test_an_export_leaves_out_what_is_asked_and_its_name_and_its_audit_entry_say_so(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, reader: StandInReader
) -> None:
    """BIRD's field names, no SQL, no results, another name for the database, and no graph to describe tables."""
    one_set, _, _ = frozen_for_export(client, sign_in, db, connection, url, reader)
    asked = {"format": "bird", "sql": "false", "results": "false", "db_id": "retail_a"}
    answer = client.get(f"{one_set}/versions/1/export", params=asked)
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-disposition"] == 'attachment; filename="baseline-v1-bird-no-sql-no-results.zip"'
    wanted = reader.asked[0][3]
    assert (wanted["format"], wanted["sql"], wanted["results"], wanted["db_id"]) == ("bird", False, False, "retail_a")
    assert "build_id" not in wanted, "no graph now: the reader is told there is none"
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.version_exported")).one()
    assert (entry.details["format"], entry.details["db_id"], entry.details["left_out"]) == (
        "bird",
        "retail_a",
        ["reference SQL", "expected results"],
    )


def test_an_export_is_refused_for_a_choice_that_is_not_one_a_version_not_whole_and_a_person_not_in_the_workspace(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, reader: StandInReader
) -> None:
    """A format or a database name that is not one; a package not as the version recorded it; no session, a
    person of another workspace, another workspace's address, a version that is not there. Nothing is audited."""
    one_set, _, _ = frozen_for_export(client, sign_in, db, connection, url, reader)
    there = f"{one_set}/versions/1/export"
    assert client.get(there, params={"format": "csv"}).status_code == 422
    for wrong in ("has space", "../x", "a" * 65):
        refused = client.get(there, params={"db_id": wrong})
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_export")
    assert reader.asked == []
    reader.answers["export"] = PackageUnreadable("A task's package is not as this version recorded it.")
    refused = client.get(there)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "version_incomplete")
    assert client.get(f"{one_set}/versions/9/export").json() == NOT_FOUND
    elsewhere = there.replace(str(team["workspace"].id), str(team["other"].id))
    assert client.get(elsewhere).json() == NOT_FOUND
    sign_in("outsider@example.com")
    assert client.get(there).json() == NOT_FOUND
    client.post("/api/auth/sign-out")
    assert client.get(there).status_code == 401
    assert db.scalars(select(AuditEntry).where(AuditEntry.action == "task_set.version_exported")).all() == []
