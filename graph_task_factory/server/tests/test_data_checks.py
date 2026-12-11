"""Checks of tasks' data through the API: starting one, how tasks then stand, re-validating, and what a set says."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import data_checks, task_edits, tasks
from graph_task_factory.dal.models import AuditEntry, Connection, DataCheck, Task, TaskEdit
from graph_task_factory.server.tests.conftest import RecordedJobs, StandInReader
from graph_task_factory.server.tests.test_evaluations import runner
from graph_task_factory.server.tests.test_runs import graph
from graph_task_factory.server.tests.test_task_sets import a_connection, accepted, checks_for
from graph_task_factory.server.tests.test_tasks import PACKAGE, STATE
from graph_task_factory.utils.jobs import CHECK_DATA, CHECK_EDIT

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
PATIENCE = data_checks.CheckPatience()
STALE = "Its reference SQL no longer returns the result it was validated with."


def moment(seconds: int = 0) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)


@pytest.fixture
def connection(db: Db, team: dict) -> Connection:
    return a_connection(db, team["workspace"].id)


@pytest.fixture
def base(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}"


@pytest.fixture
def held(db: Db, connection: Connection) -> list[Task]:
    """Three approved tasks of the connection."""
    return accepted(db, connection, 3)


def carried_out(db: Db, check_id: str, found: dict[uuid.UUID, tuple[str, str]], at: datetime | None = None) -> None:
    """Do what the builder would: claim the check and write what it found of each task named."""
    at = at or moment()
    mine = data_checks.claim(db, uuid.UUID(check_id), at)
    assert mine is not None
    covered = data_checks.to_check(db, mine)
    data_checks.taken_up(db, mine, at, len(covered))
    for task, revision in covered:
        standing, reason = found.get(task.id, ("answers", ""))
        changed = {"orders": "its row count changed"} if standing == "stale" else {}
        assert data_checks.record(db, mine, revision.id, at, standing, reason, changed)
    assert data_checks.finish(db, mine, at, "finished")
    db.commit()


def test_an_editor_starts_a_check_and_it_is_sent_to_the_builder_by_name(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, connection: Connection, base: str, held: list
) -> None:
    """The list says a check may start and how many tasks it covers; the answer is the queued check; it is
    audited; a second is refused while the first is under way."""
    url = f"{base}/connections/{connection.id}/data-checks"
    sign_in("editor@example.com")
    before = client.get(url).json()
    assert (before["checks"], before["can_start"], before["code"], before["tasks"]) == ([], True, "", 3)
    started = client.post(url)
    assert started.status_code == 202, started.text
    check = started.json()
    assert (check["status"], check["origin"], check["requested_by"], check["task_id"]) == (
        "queued",
        "person",
        "Editor",
        None,
    )
    assert (check["tasks"], check["answers"], check["stale"], check["not_checked"]) == (None, 0, 0, 0)
    assert jobs.sent == [(CHECK_DATA, check["id"])]
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "tasks.check_started")).one()
    assert entry.details == {"id": str(connection.id), "check": check["id"], "tasks": 3}
    now = client.get(url).json()
    assert (now["can_start"], now["code"], [c["id"] for c in now["checks"]]) == (
        False,
        "already_checking",
        [check["id"]],
    )
    again = client.post(url)
    assert (again.status_code, again.json()["error"]["code"]) == (409, "already_checking")


def test_what_a_check_found_is_on_the_check_in_the_list_of_tasks_and_on_each_task(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    connection: Connection,
    base: str,
    held: list[Task],
    reader: StandInReader,
) -> None:
    """One stale, one that could not be checked, one answering: the check counts them; the list of tasks is
    narrowed by each and counts each; the stale task's page says why and which table changed. No row anywhere."""
    url = f"{base}/connections/{connection.id}/data-checks"
    sign_in("editor@example.com")
    check = client.post(url).json()
    one, two, three = held
    carried_out(
        db, check["id"], {one.id: ("stale", STALE), two.id: ("not_checked", "It could not be checked: no answer.")}
    )
    sign_in("viewer@example.com")
    read = client.get(f"{url}/{check['id']}").json()
    assert (read["status"], read["tasks"], read["answers"], read["stale"], read["not_checked"]) == (
        "finished",
        3,
        1,
        1,
        1,
    )

    listed = client.get(f"{base}/tasks").json()
    assert listed["data_counts"] == {"answers": 1, "stale": 1, "not_checked": 1}
    assert {t["id"]: t["data"] for t in listed["tasks"]} == {
        str(one.id): "stale",
        str(two.id): "not_checked",
        str(three.id): "answers",
    }
    for data, wanted in (("stale", one), ("not_checked", two), ("answers", three)):
        narrowed = client.get(f"{base}/tasks", params={"data": data}).json()
        assert [t["id"] for t in narrowed["tasks"]] == [str(wanted.id)] and narrowed["total"] == 1
    assert client.get(f"{base}/tasks", params={"data": "fresh"}).status_code == 422

    reader.answers = {"package": PACKAGE, "state": STATE}
    page = client.get(f"{base}/tasks/{one.id}").json()
    assert (page["data"], page["data_check"]["standing"], page["data_check"]["reason"]) == ("stale", "stale", STALE)
    assert page["data_check"]["changed"] == [{"table": "orders", "how": "its row count changed"}]
    assert page["data_check"]["origin"] == "person" and page["data_checked_at"] is not None
    unchecked = client.get(f"{base}/tasks/{two.id}").json()
    assert (unchecked["data"], unchecked["data_check"]) == ("not_checked", None)
    assert [c["standing"] for c in unchecked["data_checks"]] == ["not_checked"], "kept in its history all the same"
    assert "High Street" not in read.__str__() and "rows" not in read


def test_one_task_is_checked_from_its_own_page_whatever_its_review(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, connection: Connection, base: str, held: list
) -> None:
    """A check of one task names it, covers it alone, and is audited with the task."""
    task = held[1]
    tasks.review(db, task, 1, "rejected", "trivial", "", None, moment())
    db.commit()
    sign_in("editor@example.com")
    started = client.post(f"{base}/tasks/{task.id}/data-check")
    assert started.status_code == 202, started.text
    check = started.json()
    assert (check["task_id"], check["status"]) == (str(task.id), "queued") and jobs.sent == [(CHECK_DATA, check["id"])]
    carried_out(db, check["id"], {task.id: ("stale", STALE)})
    assert client.get(f"{base}/connections/{connection.id}/data-checks/{check['id']}").json()["tasks"] == 1
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "tasks.check_started")).one()
    assert entry.details == {"id": str(connection.id), "check": check["id"], "task": str(task.id)}


def test_a_check_is_refused_with_nothing_to_check_and_fails_plainly_when_it_cannot_be_queued(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, connection: Connection, base: str
) -> None:
    """No task: refused, saying so. The queue down: the check is failed, and another may be started."""
    url = f"{base}/connections/{connection.id}/data-checks"
    sign_in("editor@example.com")
    empty = client.get(url).json()
    assert (empty["can_start"], empty["code"], empty["tasks"]) == (False, "nothing_to_check", 0)
    refused = client.post(url)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "nothing_to_check")
    accepted(db, connection, 1)
    jobs.down = True
    down = client.post(url)
    assert (down.status_code, down.json()["error"]["code"]) == (503, "queue_unavailable")
    (failed,) = client.get(url).json()["checks"]
    assert failed["status"] == "failed" and "queue is not answering" in failed["stopped"]
    jobs.down = False
    assert client.post(url).status_code == 202


def test_a_check_that_went_silent_reads_as_failed_and_gives_up_its_place(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, base: str, held: list
) -> None:
    """Running, and not heard from for longer than is allowed: failed, saying what it found is kept."""
    url = f"{base}/connections/{connection.id}/data-checks"
    sign_in("editor@example.com")
    check = client.post(url).json()
    mine = data_checks.claim(db, uuid.UUID(check["id"]), moment(-600))
    db.commit()
    read = client.get(f"{url}/{check['id']}").json()
    assert read["status"] == "failed" and "did not finish" in read["stopped"]
    assert client.get(url).json()["can_start"] is True and mine is not None
    assert client.post(url).status_code == 202


def test_a_stale_task_is_re_validated_as_an_edit_that_changes_nothing(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    jobs: RecordedJobs,
    connection: Connection,
    base: str,
    held: list[Task],
    reader: StandInReader,
) -> None:
    """The task's own title, question and SQL are queued for the nine checks, recorded as a re-validation and
    audited. Passed, it is the task's next revision, re-validated and waiting for review, and not stale."""
    runner(db)
    graph(db, connection)
    reader.answers = {"package": PACKAGE, "state": STATE}
    task = held[0]
    sign_in("editor@example.com")
    check = client.post(f"{base}/connections/{connection.id}/data-checks").json()
    carried_out(db, check["id"], {task.id: ("stale", STALE)})
    jobs.sent.clear()

    asked = client.post(f"{base}/tasks/{task.id}/revalidation")
    assert asked.status_code == 202, asked.text
    edit = asked.json()
    assert (edit["kind"], edit["status"], edit["from_revision"]) == ("revalidation", "queued", 1)
    assert (edit["title"], edit["question"], edit["sql"]) == (PACKAGE["title"], PACKAGE["question"], PACKAGE["sql"])
    assert jobs.sent == [(CHECK_EDIT, edit["id"])]
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task.revalidation_submitted")).one()
    assert entry.details["task"] == str(task.id) and entry.details["edit"] == edit["id"]
    assert "sql_characters" not in entry.details

    mine = task_edits.claim(db, uuid.UUID(edit["id"]), moment())
    place = f"packages/{connection.id}/{mine.id}/{task.id}"
    found = {"shape": "filter", "difficulty": "easy", "tables": ["t"], "left_outline": False, "checks": []}
    assert task_edits.accept(db, mine, moment(), package=place, result_hash="h2", snapshot="s-2", **found) is not None
    db.commit()
    page = client.get(f"{base}/tasks/{task.id}").json()
    assert (page["revision"], page["standing"], page["data"], page["origin"]) == (
        2,
        "waiting",
        "not_checked",
        "revalidated",
    )
    listed = client.get(f"{base}/tasks/{task.id}/revisions").json()
    assert [(r["number"], r["origin"]) for r in listed["revisions"]] == [(2, "revalidated"), (1, "generated")]
    assert [(h["revision"], h["why"]) for h in listed["history"]][0] == (2, "revalidated")
    assert db.get(TaskEdit, uuid.UUID(edit["id"])).kind == "revalidation"


def test_re_validation_is_only_for_a_task_known_to_be_stale_and_for_the_reasons_an_edit_is_refused(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    jobs: RecordedJobs,
    connection: Connection,
    base: str,
    held: list[Task],
    reader: StandInReader,
) -> None:
    """A task never checked, or that still answers: refused. A stale one with no graph: refused as an edit is."""
    reader.answers = {"package": PACKAGE, "state": STATE}
    task = held[0]
    sign_in("editor@example.com")
    never = client.post(f"{base}/tasks/{task.id}/revalidation")
    assert (never.status_code, never.json()["error"]["code"]) == (409, "not_stale")
    check = client.post(f"{base}/connections/{connection.id}/data-checks").json()
    carried_out(db, check["id"], {held[1].id: ("stale", STALE)})
    answers = client.post(f"{base}/tasks/{task.id}/revalidation")
    assert (answers.status_code, answers.json()["error"]["code"]) == (409, "not_stale")
    jobs.sent.clear()
    refused = client.post(f"{base}/tasks/{held[1].id}/revalidation")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "no_runner")
    assert jobs.sent == [] and db.scalars(select(TaskEdit)).all() == []


def test_a_set_says_which_tasks_are_stale_and_which_were_not_checked_since_the_graph_was_built(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    connection: Connection,
    base: str,
    held: list[Task],
    reader: StandInReader,
) -> None:
    """A stale task stops the set being frozen, in the set's own answer and when freezing is tried. A task not
    checked since the build is named and does not stop it."""
    graph(db, connection)
    checks_for(reader)
    reader.answers["state"] = STATE
    sign_in("editor@example.com")
    made = client.post(
        f"{base}/task-sets", json={"connection_id": str(connection.id), "name": "Baseline", "note": ""}
    ).json()
    one_set = f"{base}/task-sets/{made['id']}"
    one, two, three = held
    assert client.put(f"{one_set}/tasks", json={"task_ids": [str(t.id) for t in held]}).status_code == 200
    before = client.get(one_set).json()
    assert before["blockers"] == []
    (note,) = before["notes"]
    assert (
        note["code"] == "not_checked_lately"
        and "3 tasks have not been checked since the graph was last built" in note["message"]
    )

    check = client.post(f"{base}/connections/{connection.id}/data-checks").json()
    carried_out(db, check["id"], {one.id: ("stale", STALE), two.id: ("not_checked", "No answer.")})
    now = client.get(one_set).json()
    (blocker,) = now["blockers"]
    assert (blocker["code"], blocker["task_ids"]) == ("stale", [str(one.id)])
    assert "1 task is stale" in blocker["message"] and "Re-validate it, or take it out." in blocker["message"]
    (note,) = now["notes"]
    assert (note["code"], note["task_ids"]) == ("not_checked_lately", [str(two.id)])
    assert {i["id"]: i["data"] for i in now["items"]} == {
        str(one.id): "stale",
        str(two.id): "not_checked",
        str(three.id): "answers",
    }
    refused = client.post(f"{one_set}/freeze", json={"note": ""})
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "cannot_freeze")
    assert "stale" in refused.json()["error"]["message"]
    assert client.delete(f"{one_set}/tasks/{one.id}").status_code in (200, 204)
    assert client.post(f"{one_set}/freeze", json={"note": ""}).status_code == 201, "not checked does not refuse"


ROUTES = [
    ("get", "/connections/{connection}/data-checks", False),
    ("post", "/connections/{connection}/data-checks", True),
    ("get", "/connections/{connection}/data-checks/{check}", False),
    ("post", "/tasks/{task}/data-check", True),
    ("post", "/tasks/{task}/revalidation", True),
]


@pytest.mark.parametrize(("method", "path", "changes"), ROUTES)
def test_every_route_needs_a_session_a_member_and_an_editor_where_it_changes_something(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    team: dict,
    connection: Connection,
    base: str,
    held: list[Task],
    method: str,
    path: str,
    changes: bool,
) -> None:
    """No session: 401. A person of another workspace, and another workspace's address: not found. A viewer
    reads, and is refused what changes something."""
    check = data_checks.start(db, connection.id, None, moment(-3600), PATIENCE)
    data_checks.fail_unstarted(db, check, moment(-3500), "Not sent.")
    db.commit()
    path = path.format(connection=connection.id, check=check.id, task=held[0].id)
    ask = getattr(client, method)
    assert ask(base + path).status_code == 401
    sign_in("outsider@example.com")
    assert ask(base + path).json() == NOT_FOUND
    assert ask(f"/api/workspaces/{team['other'].id}" + path).json() == NOT_FOUND
    sign_in("viewer@example.com")
    assert ask(base + path).status_code == (403 if changes else 200)


def test_a_check_of_another_connection_is_not_found(
    client: TestClient, sign_in: Callable, db: Db, team: dict, connection: Connection, base: str
) -> None:
    """A check is read through its own connection."""
    other = a_connection(db, team["workspace"].id, "Ledger")
    check = data_checks.start(db, other.id, None, moment(), PATIENCE)
    db.commit()
    sign_in("viewer@example.com")
    assert client.get(f"{base}/connections/{connection.id}/data-checks/{check.id}").json() == NOT_FOUND
    assert client.get(f"{base}/connections/{connection.id}/data-checks/not-an-id").json() == NOT_FOUND
    assert client.get(f"{base}/connections/{other.id}/data-checks/{check.id}").status_code == 200
    assert db.get(DataCheck, check.id).connection_id == other.id
