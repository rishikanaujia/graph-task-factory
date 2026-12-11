"""Editing a task through the API: when an edit may be submitted, who may do what, revisions, comparing, restoring."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import cost, decisions, task_edits, tasks, workspace_settings
from graph_task_factory.dal.models import AuditEntry, Connection, Task, TaskEdit
from graph_task_factory.dal.workspace_settings import RunSettings
from graph_task_factory.server.graphs import PackageUnreadable
from graph_task_factory.server.tests.conftest import RecordedJobs, StandInReader
from graph_task_factory.server.tests.test_evaluations import runner
from graph_task_factory.server.tests.test_runs import graph
from graph_task_factory.server.tests.test_task_sets import a_connection, accepted, at
from graph_task_factory.server.tests.test_tasks import PACKAGE, STATE
from graph_task_factory.utils.jobs import CHECK_EDIT

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
PATIENCE = task_edits.EditPatience()
NEW_SQL = "SELECT s.name\nFROM stores s\nWHERE s.region = 'North'"
EDIT = {"revision": 1, "title": "Stores in the north", "question": "Which stores are in the north?", "sql": NEW_SQL}
# What the runner would write of the checks: a sentence each, and data that is never kept.
CHECKS = [{"name": "solvers_agree", "passed": True, "detail": "3 of 3 agreed.", "data": {"runs": []}}]
SECOND = PACKAGE | {
    "title": EDIT["title"],
    "question": EDIT["question"],
    "sql": NEW_SQL,
    "rows": [["Northgate"]],
    "total_rows": 1,
    "tables": [{"name": "stores", "rows": 12, "checksum": None, "signature": "sig-s"}],
    "outline": None,
    "provenance": {"origin": "edited"},
}


@pytest.fixture
def connection(db: Db, team: dict) -> Connection:
    return a_connection(db, team["workspace"].id)


@pytest.fixture
def task(db: Db, connection: Connection, reader: StandInReader) -> Task:
    """An approved task of a connection with a runner and a graph that is what the workspace decided. The
    reader answers with the first revision's package for a run's id and the second's for an edit's."""
    runner(db)
    graph(db, connection)
    (made,) = accepted(db, connection, 1)
    reader.answers["package"] = lambda middle: PACKAGE if middle == made.run_id else SECOND
    reader.answers["state"] = STATE
    return made


@pytest.fixture
def url(team: dict, task: Task) -> str:
    return f"/api/workspaces/{team['workspace'].id}/tasks/{task.id}"


def submitted(client: TestClient, url: str, **changed: Any) -> dict:
    answer = client.post(f"{url}/edits", json=EDIT | changed)
    assert answer.status_code == 202, answer.text
    return answer.json()


def checked(db: Db, edit_id: str, passes: bool = True, check: str = "solvers_agree") -> None:
    """Do what the runner would: claim the edit and write how the checks decided."""
    mine = task_edits.claim(db, uuid.UUID(edit_id), at(5))
    assert mine is not None
    if passes:
        found = {"shape": "not measured", "difficulty": "not measured", "tables": ["stores"], "left_outline": True}
        place = f"packages/{db.get(Task, mine.task_id).connection_id}/{mine.id}/{mine.task_id}"
        made = task_edits.accept(
            db, mine, at(6), package=place, result_hash="h2", snapshot="s-2", checks=CHECKS, **found
        )
        assert made is not None
    else:
        refused = [{"name": check, "passed": False, "detail": "No.", "data": {"runs": [{"run": 1, "sql": "SELECT 9"}]}}]
        assert task_edits.refuse(db, mine, at(6), outcome="unsolved", failed_check=check, reason="No.", checks=refused)
    db.commit()


def test_the_form_gives_what_an_edit_starts_from_and_what_it_is_checked_with(
    client: TestClient, sign_in: Callable, url: str
) -> None:
    """The current revision's title, question and SQL, the nine checks in order, the solver's model, the bounds."""
    sign_in("viewer@example.com")
    form = client.get(f"{url}/edit-form").json()
    assert (form["can_submit"], form["code"], form["reason"], form["under_way"]) == (True, "", "", None)
    assert (form["revision"], form["title"], form["question"], form["sql"]) == (
        1,
        PACKAGE["title"],
        PACKAGE["question"],
        PACKAGE["sql"],
    )
    assert len(form["checks"]) == 9 and form["checks"][-1] == "solvers_agree"
    local = {"provider": "ollama", "model": "small", "local": True}
    assert form["models"] == [{"role": "solver", **local}, {"role": "describer", **local}]
    assert (form["max_title"], form["max_question"], form["max_sql"]) == (200, 4000, 20000)


def test_an_editor_submits_an_edit_and_it_is_sent_by_name_with_its_graph_and_models(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, url: str, task: Task
) -> None:
    """The answer is the queued edit. Its record names the graph and the models; the audit entry says how long
    the title, question and SQL were and nothing of what they said."""
    sign_in("editor@example.com")
    new = submitted(client, url)
    assert (new["status"], new["from_revision"], new["revision"], new["requested_by"]) == ("queued", 1, None, "Editor")
    assert (new["title"], new["question"], new["sql"], new["checks"]) == (EDIT["title"], EDIT["question"], NEW_SQL, [])
    assert jobs.sent == [(CHECK_EDIT, new["id"])]
    edit = db.get(TaskEdit, uuid.UUID(new["id"]))
    small = {"provider": "ollama", "model": "small"}
    assert edit.asked == {"models": {"solver": small, "describer": small}, "hide_personal_names": False}
    assert edit.build_id is not None
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task.edit_submitted")).one()
    assert entry.details == {
        "task": str(task.id),
        "edit": new["id"],
        "from_revision": 1,
        "models": {"describer": "ollama small", "solver": "ollama small"},
        "title_characters": len(EDIT["title"]),
        "question_characters": len(EDIT["question"]),
        "sql_characters": len(NEW_SQL),
    }
    assert "north" not in str(entry.details).lower()
    # The task is as it was until the checks pass.
    assert client.get(url).json()["revision"] == 1
    form = client.get(f"{url}/edit-form").json()
    assert (form["can_submit"], form["code"], form["under_way"]["id"]) == (False, "already_editing", new["id"])
    again = client.post(f"{url}/edits", json=EDIT)
    assert (again.status_code, again.json()["error"]["code"]) == (409, "already_editing")


def test_a_passed_edit_is_the_tasks_next_revision_waiting_for_review_and_is_read_in_full(
    client: TestClient, sign_in: Callable, db: Db, url: str, reader: StandInReader, task: Task
) -> None:
    """The task's page shows revision 2 with its own package, found by the edit's id; revision 1 is still read."""
    sign_in("editor@example.com")
    new = submitted(client, url)
    checked(db, new["id"])
    edit = client.get(f"{url}/edits/{new['id']}").json()
    assert (edit["status"], edit["outcome"], edit["revision"], edit["failed_check"]) == ("passed", "accepted", 2, "")
    assert edit["checks"] == [{"name": "solvers_agree", "passed": True, "detail": "3 of 3 agreed."}]

    page = client.get(url).json()
    assert (page["revision"], page["title"], page["standing"], page["shape"]) == (
        2,
        EDIT["title"],
        "waiting",
        "not measured",
    )
    assert (page["revisions"], page["edited"], page["left_outline"], page["refused_before"]) == (2, True, True, 0)
    assert page["package"]["sql"] == NEW_SQL and page["package"]["outline"] is None
    asked = [a for a in reader.asked if a[2] == "package"][-1]
    assert asked[1] == new["id"] and asked[3]["task"] == str(task.id)

    listed = client.get(f"{url}/revisions").json()
    assert listed["current"] == 2
    assert [(r["number"], r["current"], r["origin"], r["standing"], r["made_by"]) for r in listed["revisions"]] == [
        (2, True, "edited", "waiting", "Editor"),
        (1, False, "generated", "approved", None),
    ]
    assert [(h["revision"], h["was"], h["why"], h["by"]) for h in listed["history"]] == [
        (2, 1, "edited", "Editor"),
        (1, None, "generated", None),
    ]
    first = client.get(f"{url}/revisions/1").json()
    assert (first["number"], first["current"], first["title"]) == (1, False, "T0")
    assert first["package"]["sql"] == PACKAGE["sql"] and [r["decision"] for r in first["reviews"]] == ["approved"]
    assert client.get(f"{url}/revisions/2").json()["reviews"] == []
    for missing in ("3", "0", "two", "1e3"):
        assert client.get(f"{url}/revisions/{missing}").json() == NOT_FOUND


def test_a_refused_edit_changes_nothing_and_says_which_check_refused_it(
    client: TestClient, sign_in: Callable, db: Db, url: str
) -> None:
    """The edit is listed with the check and its sentence and what a solver wrote; the next revision counts it."""
    sign_in("editor@example.com")
    first = submitted(client, url)
    checked(db, first["id"], passes=False)
    page = client.get(url).json()
    assert (page["revision"], page["standing"], page["title"]) == (1, "approved", "T0")
    (edit,) = client.get(f"{url}/edits").json()["edits"]
    assert (edit["status"], edit["outcome"], edit["failed_check"], edit["reason"]) == (
        "refused",
        "unsolved",
        "solvers_agree",
        "No.",
    )
    assert edit["solver_runs"] == [{"run": 1, "provider": "", "model": "", "sql": "SELECT 9", "outcome": ""}]
    assert client.get(f"{url}/edit-form").json()["can_submit"] is True

    second = submitted(client, url, question="Which stores are in the northern region?")
    checked(db, second["id"])
    page = client.get(url).json()
    assert (page["revision"], page["refused_before"], page["refused_by_solvers"]) == (2, 1, 1)
    assert [e["status"] for e in client.get(f"{url}/edits").json()["edits"]] == ["passed", "refused"]


@pytest.mark.parametrize(
    ("changed", "status", "code", "said"),
    [
        ({"revision": 2}, 422, "invalid_edit", "it is at revision 1"),
        ({"title": "  "}, 422, "invalid_edit", "needs a title"),
        ({"sql": "S" * 20001}, 422, "invalid_edit", "at most 20,000"),
        ({k: PACKAGE[k] for k in ("title", "question", "sql")}, 422, "nothing_changed", "nothing was changed"),
        ({"note": "x"}, 422, "invalid_request", ""),
    ],
)
def test_an_edit_that_cannot_be_taken_says_why_and_nothing_is_sent(
    client: TestClient,
    sign_in: Callable,
    jobs: RecordedJobs,
    url: str,
    changed: dict,
    status: int,
    code: str,
    said: str,
) -> None:
    """Another revision than the current, an empty or over-long field, nothing changed, a field that is not one."""
    sign_in("editor@example.com")
    answer = client.post(f"{url}/edits", json=EDIT | changed)
    assert answer.status_code == status, answer.text
    error = answer.json()["error"]
    assert error["code"] == code and said in error["message"] and jobs.sent == []


@pytest.mark.parametrize("why", ["no_runner", "no_graph", "decisions_waiting", "models_not_local", "package"])
def test_an_edit_is_refused_for_the_reason_the_form_gives(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    connection: Connection,
    team: dict,
    reader: StandInReader,
    jobs: RecordedJobs,
    why: str,
) -> None:
    """No runner, no graph, a decision not in the graph, a model that would leave an installation that keeps
    everything, a package that cannot be read: the form says so, and submitting is refused the same way."""
    if why != "no_runner":
        runner(db)
    if why != "no_graph":
        graph(db, connection)
    (made,) = accepted(db, connection, 1)
    reader.answers["package"] = PACKAGE
    code = why
    if why == "decisions_waiting":
        decisions.decide_column(db, connection.id, ("orders", "note"), "excluded", None, at())
        db.commit()
    elif why == "models_not_local":
        chosen = RunSettings(role_models={"solver": {"provider": "litellm", "model": "big"}}, local_only=True)
        workspace_settings.set_run_settings(db, team["workspace"].id, chosen, None, at())
        db.commit()
    elif why == "package":
        reader.answers["package"] = PackageUnreadable("The package is missing.")
        code = "package_unreadable"
    url = f"/api/workspaces/{team['workspace'].id}/tasks/{made.id}"
    sign_in("editor@example.com")
    form = client.get(f"{url}/edit-form").json()
    assert (form["can_submit"], form["code"]) == (False, code) and form["reason"]
    answer = client.post(f"{url}/edits", json=EDIT)
    assert (answer.status_code, answer.json()["error"]) == (409, {"code": code, "message": form["reason"]})
    assert jobs.sent == [] and db.scalars(select(TaskEdit)).all() == []


def test_an_edit_that_cannot_be_queued_fails_and_frees_the_task(
    client: TestClient, sign_in: Callable, jobs: RecordedJobs, url: str
) -> None:
    """The queue is not answering: the edit is failed saying so, and another may be submitted."""
    sign_in("editor@example.com")
    jobs.down = True
    answer = client.post(f"{url}/edits", json=EDIT)
    assert (answer.status_code, answer.json()["error"]["code"]) == (503, "queue_unavailable")
    (edit,) = client.get(f"{url}/edits").json()["edits"]
    assert (edit["status"], edit["outcome"]) == ("failed", "could_not_be_queued")
    jobs.down = False
    assert submitted(client, url)["status"] == "queued"


def test_a_waiting_edit_is_withdrawn_and_one_being_checked_is_not(
    client: TestClient, sign_in: Callable, db: Db, url: str
) -> None:
    """Withdrawn while queued, with an audit entry; once the runner has it, it runs to its end. An edit being
    checked that is not heard from reads as failed."""
    sign_in("editor@example.com")
    first = submitted(client, url)
    gone = client.post(f"{url}/edits/{first['id']}/withdraw")
    assert gone.status_code == 200 and (gone.json()["status"], gone.json()["outcome"]) == ("failed", "withdrawn")
    assert db.scalars(select(AuditEntry).where(AuditEntry.action == "task.edit_withdrawn")).one().details == {
        "task": url.rsplit("/", 1)[1],
        "edit": first["id"],
    }
    second = submitted(client, url)
    mine = task_edits.claim(db, uuid.UUID(second["id"]), datetime.now(UTC))
    db.commit()
    refused = client.post(f"{url}/edits/{second['id']}/withdraw")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "not_waiting")
    assert client.get(f"{url}/edits/{second['id']}").json()["status"] == "checking"
    # Claimed long ago and never heard from.
    mine.claimed_at = datetime.now(UTC) - timedelta(hours=1)
    db.commit()
    silent = client.get(f"{url}/edits/{second['id']}").json()
    assert (silent["status"], silent["outcome"]) == ("failed", "did_not_finish")
    assert client.get(f"{url}/edit-form").json()["can_submit"] is True


def test_two_revisions_are_laid_side_by_side_with_what_differs(
    client: TestClient, sign_in: Callable, db: Db, url: str
) -> None:
    """Title, question, SQL line by line, tables, outline and result; a revision compared with itself differs
    in nothing."""
    sign_in("editor@example.com")
    checked(db, submitted(client, url)["id"])
    sign_in("viewer@example.com")
    found = client.get(f"{url}/revisions/1/compare/2").json()
    assert (found["a"]["number"], found["b"]["number"]) == (1, 2)
    assert [found[f"{part}_changed"] for part in ("title", "question", "sql", "tables", "outline")] == [True] * 5
    assert found["same_result"] is False
    assert found["a"]["package"]["rows"] == PACKAGE["rows"] and found["b"]["package"]["rows"] == [["Northgate"]]
    assert found["sql_lines"] == [
        {"side": "a", "text": PACKAGE["sql"]},
        {"side": "b", "text": "SELECT s.name"},
        {"side": "b", "text": "FROM stores s"},
        {"side": "b", "text": "WHERE s.region = 'North'"},
    ]
    same = client.get(f"{url}/revisions/2/compare/2").json()
    assert [same[f"{part}_changed"] for part in ("title", "question", "sql", "tables", "outline")] == [False] * 5
    assert same["same_result"] is True and {line["side"] for line in same["sql_lines"]} == {"both"}
    assert client.get(f"{url}/revisions/1/compare/3").json() == NOT_FOUND


def test_a_revision_whose_package_cannot_be_read_is_still_compared_as_far_as_is_known(
    client: TestClient, sign_in: Callable, db: Db, url: str, reader: StandInReader, task: Task
) -> None:
    """The second revision's package is gone: its record is returned with why, and what differs is not said."""
    sign_in("editor@example.com")
    checked(db, submitted(client, url)["id"])
    gone = PackageUnreadable("The package is missing.")
    reader.answers["package"] = lambda middle: PACKAGE if middle == task.run_id else gone
    found = client.get(f"{url}/revisions/1/compare/2").json()
    assert found["b"]["package"] is None and found["b"]["package_problem"] == "The package is missing."
    assert (found["sql_changed"], found["same_result"], found["sql_lines"]) == (None, False, [])


def test_an_editor_restores_an_earlier_revision_and_it_stands_as_it_was_reviewed(
    client: TestClient, sign_in: Callable, db: Db, url: str, task: Task
) -> None:
    """Revision 1 is the task again, approved as it was; no revision is added; it is audited; a set holding
    the task sees it approved again."""
    sign_in("editor@example.com")
    checked(db, submitted(client, url)["id"])
    assert client.get(url).json()["standing"] == "waiting"
    restored = client.post(f"{url}/revisions/1/restore")
    assert restored.status_code == 200, restored.text
    listed = restored.json()
    assert listed["current"] == 1 and [r["number"] for r in listed["revisions"]] == [2, 1]
    assert [(h["revision"], h["was"], h["why"], h["by"]) for h in listed["history"]][0] == (1, 2, "restored", "Editor")
    page = client.get(url).json()
    assert (page["revision"], page["title"], page["standing"], page["edited"]) == (1, "T0", "approved", False)
    assert page["package"]["sql"] == PACKAGE["sql"]
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "task.revision_restored")).one()
    assert entry.details == {"task": str(task.id), "revision": 1, "was": 2}

    for number, said in (("1", "already the task as it stands"), ("7", "no such revision")):
        refused = client.post(f"{url}/revisions/{number}/restore")
        assert refused.status_code == 409 and said in refused.json()["error"]["message"]
    submitted(client, url)
    busy = client.post(f"{url}/revisions/2/restore")
    assert (busy.status_code, busy.json()["error"]["code"]) == (409, "cannot_restore")
    assert tasks.one(db, task.id).revision.number == 1


def test_a_review_is_of_the_revision_named_and_an_old_one_cannot_be_reviewed(
    client: TestClient, sign_in: Callable, db: Db, url: str
) -> None:
    """After an edit, approving revision 1 is refused: the task is at revision 2, and that is what is reviewed."""
    sign_in("editor@example.com")
    checked(db, submitted(client, url)["id"])
    old = client.put(f"{url}/review", json={"revision": 1, "decision": "approved"})
    assert old.status_code == 422 and "it is at revision 2" in old.json()["error"]["message"]
    assert client.put(f"{url}/review", json={"revision": 2, "decision": "approved"}).json()["standing"] == "approved"
    assert [r["standing"] for r in client.get(f"{url}/revisions").json()["revisions"]] == ["approved", "approved"]


ROUTES = [
    ("get", "/edit-form", None, False),
    ("post", "/edits", EDIT, True),
    ("get", "/edits", None, False),
    ("get", "/edits/{edit}", None, False),
    ("post", "/edits/{edit}/withdraw", None, True),
    ("get", "/revisions", None, False),
    ("get", "/revisions/1", None, False),
    ("get", "/revisions/1/compare/1", None, False),
    ("post", "/revisions/1/restore", None, True),
]


@pytest.mark.parametrize(("method", "path", "body", "changes"), ROUTES)
def test_every_route_needs_a_session_a_member_and_an_editor_where_it_changes_something(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    team: dict,
    url: str,
    task: Task,
    method: str,
    path: str,
    body: dict | None,
    changes: bool,
) -> None:
    """No session: 401. A person of another workspace, and the task asked for under another workspace: not
    found. A viewer: reads, and is refused what changes something."""
    edit = task_edits.start(db, task, 1, "T", "Q?", "SELECT 1", None, at(), PATIENCE, build_id=uuid.uuid4())
    db.commit()
    path = path.replace("{edit}", str(edit.id))
    ask = getattr(client, method)
    given = {"json": body} if body is not None else {}
    assert ask(url + path, **given).status_code == 401
    sign_in("outsider@example.com")
    assert ask(url + path, **given).json() == NOT_FOUND
    elsewhere = f"/api/workspaces/{team['other'].id}/tasks/{task.id}"
    assert ask(elsewhere + path, **given).json() == NOT_FOUND
    sign_in("viewer@example.com")
    answer = ask(url + path, **given)
    assert answer.status_code == (403 if changes else 200), answer.text


def test_an_edit_or_a_revision_of_another_task_is_not_found(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, task: Task
) -> None:
    """An edit is read through its own task, and no response holds another task's."""
    (other,) = accepted(db, connection, 1)
    edit = task_edits.start(db, other, 1, "Other", "Another?", "SELECT 2", None, at(), PATIENCE, build_id=uuid.uuid4())
    db.commit()
    sign_in("editor@example.com")
    assert client.get(f"{url}/edits/{edit.id}").json() == NOT_FOUND
    assert client.post(f"{url}/edits/{edit.id}/withdraw").json() == NOT_FOUND
    assert client.get(f"{url}/edits/not-an-id").json() == NOT_FOUND
    assert client.get(f"{url}/edits").json()["edits"] == []
    assert "Another?" not in client.get(f"{url}/revisions").text


def test_an_edit_is_refused_at_the_limit_for_the_reason_the_form_gives_and_says_what_its_check_cost(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str, jobs: RecordedJobs
) -> None:
    """Under a limit with an unpriced solver, and then with the limit reached: the form says so and submitting
    is refused the same way. Below the limit an edit is taken, and read alone it says what its check cost."""
    now = datetime.now(UTC)
    workspace = connection.workspace_id
    sign_in("editor@example.com")
    cost.set_limit(db, workspace, "1", None, now)
    db.commit()

    def refusal() -> str:
        form, answer = client.get(f"{url}/edit-form").json(), client.post(f"{url}/edits", json=EDIT)
        assert (form["can_submit"], answer.status_code) == (False, 409)
        assert (form["code"], form["reason"]) == (answer.json()["error"]["code"], answer.json()["error"]["message"])
        return form["code"]

    assert refusal() == "model_has_no_price"
    cost.set_price(db, "ollama", "small", "1", "0", "admin command", now - timedelta(days=1))
    db.commit()
    edit = submitted(client, url)
    assert edit["cost"] is None, "a submitted edit has asked nothing yet, and a list carries no cost"
    of = {"workspace_id": workspace, "connection_id": connection.id, "kind": "edit", "record_id": uuid.UUID(edit["id"])}
    used = type("Used", (), {"provider": "ollama", "model": "small", "requests": 3, "prompt_tokens": 1_000_000})
    used.completion_tokens, used.unreported = 0, 0
    cost.record(db, **of, used=[used], at=now)
    db.commit()
    read = client.get(f"{url}/edits/{edit['id']}").json()["cost"]
    assert (read["cost"], read["requests"], read["complete"], read["currency"]) == ("1.00", 3, True, "USD")
    checked(db, edit["id"], passes=False)
    assert refusal() == "cost_limit_reached"
    stale = client.post(f"{url}/revalidation")
    assert stale.status_code == 409
    assert jobs.sent == [(CHECK_EDIT, edit["id"])]
