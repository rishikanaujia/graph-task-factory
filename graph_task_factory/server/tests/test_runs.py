"""Runs through the API: when one may start, what is said before it does, who may do what, and what is returned."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, decisions, runs, workspace_settings
from graph_task_factory.dal.models import AuditEntry, Connection, Run
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import RecordedJobs
from graph_task_factory.utils.jobs import RUN_TASKS
from graph_task_factory.utils.personal_data import PersonalDataSettings

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
ASK = {"count": 3, "shapes": ["ranking", "filter"], "max_joins": 2}
LOCAL = {"provider": "ollama", "model": "small", "local": True}
HOSTED = {"provider": "litellm", "model": "large", "local": False}


def at() -> datetime:
    return datetime.now(UTC)


@pytest.fixture
def connection(db: Db, team: dict) -> Connection:
    made = Connection(
        workspace_id=team["workspace"].id,
        name="Warehouse",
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


def graph(db: Db, connection: Connection, personal: PersonalDataSettings | None = None) -> uuid.UUID:
    """Give the connection a graph: a build that succeeded, with the decisions and settings as they stand."""
    build = builds.start(db, connection.id, ["orders"], None, at(), builds.BuildPatience())
    claimed = builds.claim(db, build.id, at())
    report = {
        "counts": {"tables": 4, "columns": 31, "values": 870},
        "personal_by_name": 2,
        "personal_by_values": 1,
        "personal_by_person": 1,
        "personal_data_settings": (personal or workspace_settings.personal_data(db, connection.workspace_id)).as_data(),
    }
    builds.finish(
        db,
        claimed,
        at(),
        "succeeded",
        snapshot="s-1234567",
        report=report,
        decisions=decisions.snapshot(db, connection.id),
    )
    db.commit()
    return build.id


def runner(db: Db, **roles: dict[str, Any]) -> None:
    """A runner has started and said which models it uses."""
    said = {"designer": LOCAL, "author": LOCAL, "solver": LOCAL, "describer": LOCAL} | roles
    runs.report_models(db, said, at())
    db.commit()


@pytest.fixture
def url(connection: Connection, team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/runs"


@pytest.fixture
def ready(db: Db, connection: Connection) -> uuid.UUID:
    runner(db)
    return graph(db, connection)


def claimed(db: Db, run_id: str, when: datetime | None = None) -> Run:
    run = runs.claim(db, uuid.UUID(run_id), when or at(), runs.RunPatience())
    db.commit()
    return run


def test_readiness_says_which_model_does_each_role_and_what_of_the_graph_can_reach_one(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, url: str
) -> None:
    """Before a run: each role's provider and model, whether its prompts stay here, and the graph by its counts."""
    runner(db, author=HOSTED)
    graph(db, connection)
    sign_in("viewer@example.com")
    said = client.get(f"{url}/readiness").json()
    assert (said["can_start"], said["code"], said["reason"], said["max_tasks"]) == (True, "", "", 50)
    assert said["roles"] == [
        {"role": "designer", **LOCAL, "chosen": False},
        {"role": "author", **HOSTED, "chosen": False},
        {"role": "solver", **LOCAL, "chosen": False},
        {"role": "describer", **LOCAL, "chosen": False},
    ]
    assert said["graph"] == {"snapshot": "s-1234567", "tables": 4, "columns": 31, "values": 870, "personal_columns": 4}
    assert said["names_kept"] is False


def test_a_run_is_refused_for_each_reason_with_what_to_do(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str
) -> None:
    """No runner, no model, no graph, decisions waiting, settings changed: readiness says which, and starting
    is refused with the same word."""
    sign_in("editor@example.com")

    def refusal() -> str:
        said = client.get(f"{url}/readiness").json()
        started = client.post(url, json=ASK)
        assert started.status_code == 409 and not said["can_start"]
        assert started.json()["error"] == {"code": said["code"], "message": said["reason"]}
        return said["code"]

    assert refusal() == "no_runner"
    runner(db, solver={"provider": "litellm", "model": "", "local": False})
    assert refusal() == "no_model"
    runner(db)
    assert refusal() == "no_graph"

    graph(db, connection)
    assert client.get(f"{url}/readiness").json()["can_start"] is True
    decisions.decide_column(db, connection.id, ("orders", "note"), "excluded", team["editor"].id, at())
    db.commit()
    assert refusal() == "decisions_waiting"
    assert "1 decision is not in the graph yet" in client.get(f"{url}/readiness").json()["reason"]

    graph(db, connection)
    assert client.get(f"{url}/readiness").json()["can_start"] is True
    workspace_settings.set_personal_data(
        db, connection.workspace_id, PersonalDataSettings(name_words=("email", "nickname")), team["owner"].id, at()
    )
    db.commit()
    assert refusal() == "settings_changed"
    assert db.scalar(select(Run)) is None


def test_keeping_names_from_the_model_needs_no_build_and_is_fixed_when_the_run_is_asked_for(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, ready: uuid.UUID
) -> None:
    """The setting is used when tasks are generated, not when a graph is built. A run keeps what it was when
    asked for, whatever it becomes afterwards."""
    workspace_settings.set_personal_data(
        db, connection.workspace_id, PersonalDataSettings(hide_names=True), team["owner"].id, at()
    )
    db.commit()
    sign_in("editor@example.com")
    said = client.get(f"{url}/readiness").json()
    assert (said["can_start"], said["names_kept"]) == (True, True)
    run = client.post(url, json=ASK).json()
    workspace_settings.set_personal_data(db, connection.workspace_id, PersonalDataSettings(), team["owner"].id, at())
    db.commit()
    assert client.get(f"{url}/{run['id']}").json()["asked"]["names_kept"] is True
    assert db.get(Run, uuid.UUID(run["id"])).asked["hide_personal_names"] is True


def test_starting_a_run_adds_the_record_sends_its_id_and_writes_the_audit_entry(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    connection: Connection,
    url: str,
    ready: uuid.UUID,
    jobs: RecordedJobs,
) -> None:
    """The answer is the queued run. The job carries the run's id and nothing else; the audit entry says what
    was asked for and which models."""
    sign_in("editor@example.com")
    started = client.post(url, json=ASK)
    assert started.status_code == 202, started.text
    run = started.json()
    assert (run["status"], run["stage"], run["found"], run["tasks"], run["models"]) == (
        "queued",
        "proposing",
        None,
        [],
        [],
    )
    # Each shape once, in the engine's order; what was not given takes its default.
    assert run["asked"] == {
        "count": 3,
        "shapes": ["filter", "ranking"],
        "max_joins": 2,
        "repairs": 2,
        "names_kept": False,
    }
    assert (run["connection_id"], run["connection_name"]) == (str(connection.id), "Warehouse")
    assert 0 <= run["seed"] < 2**31
    assert jobs.sent == [(RUN_TASKS, run["id"])]
    record = db.get(Run, uuid.UUID(run["id"]))
    assert record.build_id == ready
    entry = db.scalar(select(AuditEntry).where(AuditEntry.action == "run.started"))
    assert entry.details["run"] == run["id"] and entry.details["models"]["author"] == "ollama small"
    assert entry.details["asked"]["count"] == 3 and entry.target == "Warehouse"

    again = client.post(url, json=ASK)
    assert (again.status_code, again.json()["error"]["code"]) == (409, "already_running")
    assert client.get(f"{url}/readiness").json()["code"] == "already_running"
    given = client.post(url.replace(str(connection.id), str(uuid.uuid4())), json=ASK)
    assert given.status_code == 404


def test_a_given_seed_is_kept_and_a_request_out_of_bounds_is_refused(
    client: TestClient, sign_in: Callable, db: Db, url: str, ready: uuid.UUID, settings: Settings
) -> None:
    """More tasks than the installation allows, no shape, an unknown shape, too many joins: none starts a run."""
    sign_in("editor@example.com")
    too_many = client.post(url, json=ASK | {"count": 51})
    assert (too_many.status_code, too_many.json()["error"]["code"]) == (422, "too_many_tasks")
    for wrong in ({"count": 0}, {"shapes": []}, {"shapes": ["pivot"]}, {"max_joins": 4}, {"repairs": 9}, {"x": 1}):
        refused = client.post(url, json=ASK | wrong)
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_request"), wrong
    assert db.scalar(select(Run)) is None
    assert client.post(url, json=ASK | {"seed": 11}).json()["seed"] == 11


def test_a_run_that_cannot_be_queued_is_failed_and_says_so(
    client: TestClient, sign_in: Callable, db: Db, url: str, ready: uuid.UUID, jobs: RecordedJobs
) -> None:
    """The queue is down: the answer is 503, the run is recorded as failed, and another can be started."""
    sign_in("editor@example.com")
    jobs.down = True
    refused = client.post(url, json=ASK)
    assert (refused.status_code, refused.json()["error"]["code"]) == (503, "queue_unavailable")
    (run,) = client.get(url).json()["runs"]
    assert (run["status"], run["stopped"]) == (
        "failed",
        "The run could not be started: the job queue is not answering.",
    )
    jobs.down = False
    assert client.post(url, json=ASK).status_code == 202


def test_a_run_is_read_with_its_tasks_attempts_and_counts_and_no_result(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, ready: uuid.UUID
) -> None:
    """What the runner stored is what is returned: what proposing found, each task with every attempt, and the
    counts by status. A package's place on disk is not returned, only that there is one."""
    sign_in("editor@example.com")
    run_id = client.post(url, json=ASK).json()["id"]
    mine = claimed(db, run_id)
    runs.heard(db, mine, at(), models={"author": {"provider": "ollama", "model": "small"}})
    proposal = {"proposal": {"title": "T"}, "shape": "filter", "difficulty": "easy"}
    left_out = [{"outline": "Rows of orders where channel is Web", "reason": "Nobody counts these."}]
    runs.store_proposals(
        db,
        mine,
        at(),
        [proposal | {"title": "Web orders"}, proposal | {"title": "<b>Bold</b>"}, proposal | {"title": "Third"}],
        {"outlines_drawn": 6, "duplicates": 1, "proposed": 3, "refused": left_out, "not_answered": []},
    )
    first, second, _ = runs.pending_tasks(db, mine.id)
    checks = [{"name": "parses", "passed": True, "detail": "It parses."}]
    solver_run = {"run": 1, "provider": "ollama", "model": "small", "sql": "SELECT 1", "outcome": "matches"}
    runs.decide_task(
        db,
        mine,
        first.id,
        at(),
        "accepted",
        question="Which orders came by web?",
        attempts=[
            {"question": "Which?", "sql": "SELECT 1", "error": "", "checks": checks, "solver_runs": [solver_run]}
        ],
        advisory=[{"name": "reads_naturally", "passed": True, "detail": "It does."}],
        package=f"packages/{connection.id}/{mine.id}/{first.id}",
    )
    refusing = [{"name": "runs", "passed": False, "detail": "No such table."}]
    runs.decide_task(
        db,
        mine,
        second.id,
        at(),
        "rejected by the checks",
        failed_check="runs",
        reason="No such table.",
        attempts=[{"question": "Q?", "sql": "SELECT x", "error": "", "checks": refusing, "solver_runs": []}],
    )
    db.commit()

    sign_in("viewer@example.com")
    response = client.get(f"{url}/{run_id}")
    run = response.json()
    assert (run["status"], run["stage"]) == ("running", "working")
    assert run["models"] == [{"role": "author", "provider": "ollama", "model": "small", "local": None, "chosen": None}]
    assert run["found"] == {
        "outlines_drawn": 6,
        "duplicates": 1,
        "proposed": 3,
        "refused": left_out,
        "not_answered": [],
        # Stored before outlines were tried against the database: it says they were not (docs/product/R17.md).
        "tried": False,
        "dropped_when_tried": [],
    }
    assert run["counts"] == {
        "pending": 1,
        "accepted": 1,
        "ambiguous": 0,
        "unsolved": 0,
        "rejected_by_the_checks": 1,
        "not_written": 0,
    }
    one, two, three = run["tasks"]
    assert (one["place"], one["title"], one["status"], one["packaged"]) == (1, "Web orders", "accepted", True)
    assert one["attempts"][0]["solver_runs"] == [solver_run] and one["attempts"][0]["checks"] == checks
    assert one["advisory"][0]["name"] == "reads_naturally"
    # A title a model wrote is returned as the text it is.
    assert (two["title"], two["status"], two["failed_check"], two["reason"], two["packaged"]) == (
        "<b>Bold</b>",
        "rejected by the checks",
        "runs",
        "No such table.",
        False,
    )
    assert (three["status"], three["attempts"], three["decided_at"]) == ("pending", [], None)
    assert "packages/" not in response.text and '"rows"' not in response.text and "proposal" not in response.text

    (listed,) = client.get(url).json()["runs"]
    assert listed["counts"] == run["counts"] and "tasks" not in listed
    (everywhere,) = client.get(f"/api/workspaces/{team['workspace'].id}/runs").json()["runs"]
    assert everywhere == listed


def test_cancelling_ends_a_queued_run_and_asks_a_running_one(
    client: TestClient, sign_in: Callable, db: Db, url: str, ready: uuid.UUID
) -> None:
    """A queued run is cancelled at once; a running one is asked and still reads as running. Each is audited
    once, and cancelling a run that has ended does nothing."""
    sign_in("editor@example.com")
    queued = client.post(url, json=ASK).json()["id"]
    cancelled = client.post(f"{url}/{queued}/cancel").json()
    assert (cancelled["status"], cancelled["stopped"]) == ("cancelled", "Cancelled.")
    assert client.post(f"{url}/{queued}/cancel").json()["status"] == "cancelled"

    running = client.post(url, json=ASK).json()["id"]
    claimed(db, running)
    asked = client.post(f"{url}/{running}/cancel").json()
    assert (asked["status"], asked["cancel_requested"]) == ("running", True)
    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "run.cancelled")).all()
    assert [e.details["run"] for e in entries] == [queued, running]


def test_an_interrupted_run_reads_as_such_and_is_carried_on_by_sending_it_again(
    client: TestClient, sign_in: Callable, db: Db, url: str, ready: uuid.UUID, jobs: RecordedJobs
) -> None:
    """Silent for more than two minutes: interrupted, and no new run may start. Carrying on sends the same id
    to the runner; a run at work, or one that has ended, is not sent."""
    sign_in("editor@example.com")
    run_id = client.post(url, json=ASK).json()["id"]
    refused = client.post(f"{url}/{run_id}/carry-on")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "not_interrupted")
    claimed(db, run_id, at() - timedelta(minutes=5))
    assert client.get(f"{url}/{run_id}").json()["status"] == "interrupted"
    assert client.get(f"{url}/readiness").json()["code"] == "run_interrupted"
    assert client.post(url, json=ASK).json()["error"]["code"] == "run_interrupted"

    jobs.down = True
    down = client.post(f"{url}/{run_id}/carry-on")
    assert (down.status_code, down.json()["error"]["code"]) == (503, "queue_unavailable")
    jobs.down = False
    carried = client.post(f"{url}/{run_id}/carry-on")
    assert carried.status_code == 202 and carried.json()["status"] == "interrupted"
    assert jobs.sent == [(RUN_TASKS, run_id), (RUN_TASKS, run_id)]
    assert db.scalar(select(AuditEntry).where(AuditEntry.action == "run.carried_on")).details["run"] == run_id

    # An interrupted run can be cancelled, and then another may start.
    assert client.post(f"{url}/{run_id}/cancel").json()["status"] == "cancelled"
    assert client.post(f"{url}/{run_id}/carry-on").status_code == 409
    assert client.post(url, json=ASK).status_code == 202


def test_who_may_read_and_who_may_start_cancel_and_carry_on(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, team: dict, url: str, ready: uuid.UUID
) -> None:
    """No session: 401. Not a member: not found, as for a workspace that does not exist. A viewer reads and
    changes nothing. A run asked for under another connection is not found."""
    sign_in("editor@example.com")
    run_id = client.post(url, json=ASK).json()["id"]
    workspace_runs = f"/api/workspaces/{team['workspace'].id}/runs"
    reads = [url, f"{url}/readiness", f"{url}/{run_id}", workspace_runs]
    changes = [(url, ASK), (f"{url}/{run_id}/cancel", None), (f"{url}/{run_id}/carry-on", None)]

    client.post("/api/auth/sign-out")
    assert [client.get(r).status_code for r in reads] == [401] * 4
    assert [client.post(c, json=body).status_code for c, body in changes] == [401] * 3

    sign_in("outsider@example.com")
    assert [client.get(r).json() for r in reads] == [NOT_FOUND] * 4
    assert [client.post(c, json=body).json() for c, body in changes] == [NOT_FOUND] * 3
    assert client.get(f"/api/workspaces/{team['other'].id}/runs").json() == {"runs": []}

    sign_in("viewer@example.com")
    assert [client.get(r).status_code for r in reads] == [200] * 4
    assert [client.post(c, json=body).status_code for c, body in changes] == [403] * 3
    assert db.get(Run, uuid.UUID(run_id)).status == "queued"

    sign_in("editor@example.com")
    other = Connection(
        workspace_id=team["workspace"].id,
        name="Another",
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
    db.add(other)
    db.commit()
    elsewhere = url.replace(str(connection.id), str(other.id))
    assert client.get(f"{elsewhere}/{run_id}").json() == NOT_FOUND
    assert client.post(f"{elsewhere}/{run_id}/cancel").json() == NOT_FOUND
    assert client.get(f"{url}/not-an-id").json() == NOT_FOUND
    assert client.get(elsewhere).json() == {"runs": []}
