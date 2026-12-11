"""Evaluations through the API: when one may start, who may do what, what is returned, and which two compare."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import cost, evaluations, runs, task_sets, workspace_settings
from graph_task_factory.dal.models import AuditEntry, Connection, Evaluation, TaskSet, TaskSetVersion
from graph_task_factory.dal.workspace_settings import RunSettings
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.tests.conftest import RecordedJobs, StandInReader
from graph_task_factory.server.tests.test_runs import graph
from graph_task_factory.server.tests.test_task_sets import a_connection, accepted, at
from graph_task_factory.server.tests.test_tasks import PACKAGE
from graph_task_factory.utils.jobs import EVALUATE

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
LOCAL = {"provider": "ollama", "model": "small", "local": True}
SMALL = {"provider": "ollama", "model": "small"}
BIG = {"provider": "litellm", "model": "big"}
THREE = [{"show": show, **SMALL} for show in ("schema only", "schema with values", "grounded")]
PATIENCE = runs.RunPatience()


def runner(db: Db) -> None:
    """A runner has started: every role on the local model, and both providers have listed their models."""
    runs.report_models(db, dict.fromkeys(("designer", "author", "solver", "describer"), LOCAL), at())
    offers = [
        {"provider": "ollama", "local": True, "models": ["small", "smaller"], "problem": ""},
        {"provider": "litellm", "local": False, "models": ["big"], "problem": ""},
    ]
    runs.report_offers(db, offers, at())
    db.commit()


def frozen(db: Db, connection: Connection, n: int = 3, name: str = "Baseline") -> tuple[TaskSet, TaskSetVersion]:
    """A set of `n` approved tasks of the connection, frozen as its version 1."""
    held = accepted(db, connection, n)
    a_set = task_sets.create(db, connection.id, name, "", None, at())
    task_sets.add(db, a_set, [t.id for t in held], None, at())
    facts = [task_sets.Frozen(t.id, "h", f"c-{t.title}", "unchanged") for t in held]
    version = task_sets.freeze(db, a_set, "", facts, None, at())
    db.commit()
    return a_set, version


@pytest.fixture
def connection(db: Db, team: dict) -> Connection:
    return a_connection(db, team["workspace"].id)


@pytest.fixture
def base(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}"


@pytest.fixture
def ready(db: Db, connection: Connection, base: str) -> str:
    """A runner, a graph that is what the workspace decided, and a frozen version of three tasks. Returns the
    version's address."""
    runner(db)
    graph(db, connection)
    a_set, version = frozen(db, connection)
    return f"{base}/task-sets/{a_set.id}/versions/{version.number}"


def started(client: TestClient, ready: str, solvers: list[dict] | None = None) -> dict:
    answer = client.post(f"{ready}/evaluations", json={"solvers": solvers or THREE})
    assert answer.status_code == 202, answer.text
    return answer.json()


def carried_out(
    db: Db, evaluation_id: str, solved: dict[tuple[int, int], bool], not_judged: tuple[int, ...] = ()
) -> None:
    """Do what the runner would: judge each task, and write each attempt named in `solved` (place, solver)."""
    mine = evaluations.claim(db, uuid.UUID(evaluation_id), at(), PATIENCE)
    assert mine is not None and evaluations.store_tasks(db, mine, at(), 3)
    for place in (1, 2, 3):
        said = "Its data has changed: its reference SQL no longer returns the recorded result."
        evaluations.decide_task(db, mine, place, at(), place not in not_judged, said)
    for (place, solver), was in solved.items():
        found: dict[str, Any] = {
            "solved": was,
            "outcome": "exact" if was else "a different result",
            "sql": f"SELECT {place}{solver} FROM written_by_a_solver",
            "shown": ["orders", "stores"],
            "covered": place != 3,
            "provider": "ollama",
            "model": "small",
        }
        assert evaluations.record_attempt(db, mine, place, solver, at(), **found)
    assert evaluations.finish(db, mine, at(1), "finished")
    db.commit()


def test_the_form_says_what_an_evaluation_starts_with_and_whether_one_may_start(
    client: TestClient, sign_in: Callable, ready: str
) -> None:
    """Each way of showing on the workspace's solver model, what each provider offers, and the version's size."""
    sign_in("viewer@example.com")
    said = client.get(f"{ready}/evaluation-form").json()
    assert (said["can_start"], said["code"], said["reason"]) == (True, "", "")
    assert (said["ways"], said["max_solvers"], said["tasks"], said["local_only"]) == (
        ["schema only", "schema with values", "grounded"],
        6,
        3,
        False,
    )
    assert said["solvers"] == THREE and said["graph_built_at"]
    assert said["offers"] == [
        {"provider": "litellm", "local": False, "models": ["big"], "problem": ""},
        {"provider": "ollama", "local": True, "models": ["small", "smaller"], "problem": ""},
    ]


def test_an_editor_starts_an_evaluation_and_it_is_sent_by_name_with_its_id(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, ready: str, team: dict
) -> None:
    """The answer is the queued evaluation with its solvers in order and nothing decided. It is audited with
    the version's fingerprint and each solver by name."""
    sign_in("editor@example.com")
    new = started(client, ready, [THREE[2], {"show": "grounded", **BIG}])
    assert (new["status"], new["stage"], new["set_name"], new["version"]) == ("queued", "checking", "Baseline", 1)
    assert (new["tasks"], new["judged"], new["not_judged"], new["pending"]) == (3, 0, 0, 3)
    assert new["requested_by"]
    assert new["solvers"] == [
        {"number": 0, "show": "grounded", **SMALL, "solved": 0, "attempted": 0},
        {"number": 1, "show": "grounded", **BIG, "solved": 0, "attempted": 0},
    ]
    assert [r["standing"] for r in new["results"]] == ["pending"] * 3
    assert jobs.sent == [(EVALUATE, new["id"])]
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "evaluation.started")).one()
    assert (entry.actor, entry.target, entry.workspace_id) == ("editor@example.com", "Baseline", team["workspace"].id)
    assert entry.details["version"] == 1 and entry.details["fingerprint"] == new["fingerprint"]
    assert entry.details["solvers"] == ["grounded: ollama small", "grounded: litellm big"]


def test_only_editors_start_and_only_members_see(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, ready: str, base: str
) -> None:
    """No session, a viewer, a person outside the workspace; a version that is not there."""
    body = {"solvers": THREE}
    assert client.post(f"{ready}/evaluations", json=body).status_code == 401
    sign_in("viewer@example.com")
    refused = client.post(f"{ready}/evaluations", json=body)
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "not_allowed")
    assert client.get(f"{base}/evaluations").json() == {"evaluations": []}
    sign_in("outsider@example.com")
    for answer in (
        client.post(f"{ready}/evaluations", json=body),
        client.get(f"{ready}/evaluation-form"),
        client.get(f"{base}/evaluations"),
    ):
        assert answer.json() == NOT_FOUND
    sign_in("editor@example.com")
    assert client.post(f"{ready[:-1]}7/evaluations", json=body).json() == NOT_FOUND
    assert client.post(f"{base}/task-sets/{uuid.uuid4()}/versions/1/evaluations", json=body).json() == NOT_FOUND
    assert jobs.sent == [] and db.scalars(select(Evaluation)).all() == []


def test_an_evaluation_is_refused_for_each_reason_with_what_to_do(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, base: str
) -> None:
    """No runner; no graph; a decision waiting is the run's own rule and is tested there. Then one already
    under way, and one interrupted. A run under way does not stop an evaluation."""
    a_set, version = frozen(db, connection)
    address = f"{base}/task-sets/{a_set.id}/versions/{version.number}"
    sign_in("editor@example.com")

    def refusal() -> tuple[int, str]:
        answer = client.post(f"{address}/evaluations", json={"solvers": THREE})
        form = client.get(f"{address}/evaluation-form").json()
        assert (form["can_start"], form["code"]) == (False, answer.json()["error"]["code"])
        assert form["reason"] == answer.json()["error"]["message"]
        return answer.status_code, answer.json()["error"]["code"]

    assert refusal() == (409, "no_runner")
    runner(db)
    assert refusal() == (409, "no_graph")
    build_id = graph(db, connection)

    runs.start(db, connection.id, build_id, {"count": 1}, 7, None, at())
    db.commit()
    first = started(client, address)
    assert refusal() == (409, "already_evaluating")
    mine = evaluations.claim(db, uuid.UUID(first["id"]), at(-600), PATIENCE)
    db.commit()
    assert mine is not None and refusal() == (409, "evaluation_interrupted")


@pytest.mark.parametrize(
    ("solvers", "code", "said"),
    [
        ([{"show": "everything", **SMALL}], "invalid_models", "'everything' is not a way of showing"),
        ([{"show": "grounded", "provider": "ollama", "model": "huge"}], "invalid_models", "'huge' is not among"),
        ([{"show": "grounded", "provider": "elsewhere", "model": "x"}], "invalid_models", "no provider called"),
        ([THREE[0], THREE[0]], "invalid_solvers", "named twice"),
        (
            [{"show": "grounded", "provider": "ollama", "model": f"m{n}"} for n in range(7)],
            "invalid_solvers",
            "at most 6",
        ),
    ],
)
def test_solvers_that_cannot_be_used_are_refused_and_nothing_is_started(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, ready: str, solvers: list, code: str, said: str
) -> None:
    """A way of showing that is not one, a model not offered, a provider not there, one named twice, too many."""
    sign_in("editor@example.com")
    refused = client.post(f"{ready}/evaluations", json={"solvers": solvers})
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, code), refused.text
    assert said in refused.json()["error"]["message"]
    assert client.post(f"{ready}/evaluations", json={"solvers": []}).status_code == 422
    assert client.post(f"{ready}/evaluations", json={"solvers": [THREE[0] | {"key": "k"}]}).status_code == 422
    assert jobs.sent == [] and db.scalars(select(Evaluation)).all() == []


def test_a_workspace_that_keeps_everything_here_is_not_got_round_by_an_evaluation(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, ready: str, team: dict
) -> None:
    """A solver on a model that is not local is refused; the same evaluation on local models starts."""
    workspace_settings.set_run_settings(db, team["workspace"].id, RunSettings(local_only=True), None, at())
    db.commit()
    sign_in("editor@example.com")
    assert client.get(f"{ready}/evaluation-form").json()["local_only"] is True
    refused = client.post(f"{ready}/evaluations", json={"solvers": [THREE[0], {"show": "grounded", **BIG}]})
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_models")
    assert "keeps everything on this installation" in refused.json()["error"]["message"]
    assert jobs.sent == []
    assert started(client, ready)["status"] == "queued"


def test_an_evaluation_that_cannot_be_sent_is_failed_and_says_so(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, ready: str, base: str
) -> None:
    """The queue is down: the evaluation is not left queued for ever, and another can be started after."""
    jobs.down = True
    sign_in("editor@example.com")
    refused = client.post(f"{ready}/evaluations", json={"solvers": THREE})
    assert (refused.status_code, refused.json()["error"]["code"]) == (503, "queue_unavailable")
    (listed,) = client.get(f"{base}/evaluations").json()["evaluations"]
    assert (listed["status"], listed["stopped"]) == (
        "failed",
        "The evaluation could not be started: the job queue is not answering.",
    )
    jobs.down = False
    assert started(client, ready)["status"] == "queued"


def test_an_evaluation_is_read_with_each_solvers_figures_and_each_tasks_attempts(
    client: TestClient, sign_in: Callable, db: Db, reader: StandInReader, ready: str, base: str
) -> None:
    """Figures are over the tasks judged. A task opens to its attempts in full, with the question every solver
    was given; nothing returned holds the task's reference SQL or a row of its result."""
    sign_in("editor@example.com")
    new = started(client, ready, THREE[:2])
    carried_out(db, new["id"], {(1, 0): True, (1, 1): False, (3, 0): True, (3, 1): True}, not_judged=(2,))
    sign_in("viewer@example.com")
    address = f"{base}/evaluations/{new['id']}"

    read = client.get(address).json()
    assert (read["status"], read["stage"], read["stopped"]) == ("finished", "working", "")
    assert (read["tasks"], read["judged"], read["not_judged"], read["pending"]) == (3, 2, 1, 0)
    assert [(s["show"], s["solved"], s["attempted"]) for s in read["solvers"]] == [
        ("schema only", 2, 2),
        ("schema with values", 1, 2),
    ]
    assert [(r["place"], r["title"], r["standing"], [a["solved"] for a in r["attempts"]]) for r in read["results"]] == [
        (1, "T0", "judged", [True, False]),
        (2, "T1", "not_judged", []),
        (3, "T2", "judged", [True, True]),
    ]
    assert read["results"][1]["reason"].startswith("Its data has changed")
    assert "sql" not in read["results"][0]["attempts"][0]
    (listed,) = client.get(f"{base}/evaluations").json()["evaluations"]
    assert listed == {k: v for k, v in read.items() if k not in ("results", "cost")}

    reader.answers["package"] = PACKAGE
    task = client.get(f"{address}/tasks/3").json()
    assert (task["title"], task["question"], task["question_problem"]) == ("T2", "Which stores took web orders?", "")
    assert task["attempts"][1] | {"decided_at": ""} == {
        "solver": 1,
        "solved": True,
        "outcome": "exact",
        "sql": "SELECT 31 FROM written_by_a_solver",
        "tables_shown": ["orders", "stores"],
        "reference_tables_shown": False,
        "provider": "ollama",
        "model": "small",
        "decided_at": "",
    }
    for answer in (client.get(address), client.get(f"{address}/tasks/3"), client.get(f"{base}/evaluations")):
        assert "JOIN stores" not in answer.text and "Dubai Mall" not in answer.text and "packages/" not in answer.text

    # The reader cannot be asked: the attempts, which are the platform's own, are returned all the same.
    reader.answers["package"] = ApiError(503, "tasks_unavailable", "Tasks cannot be read just now.")
    without = client.get(f"{address}/tasks/1").json()
    assert (without["question"], without["question_problem"]) == (None, "Tasks cannot be read just now.")
    assert [a["solved"] for a in without["attempts"]] == [True, False]
    for missing in ("4", "0", "x", "999999999"):
        assert client.get(f"{address}/tasks/{missing}").json() == NOT_FOUND


def test_evaluations_are_listed_by_connection_and_by_version_and_not_across_workspaces(
    client: TestClient, sign_in: Callable, db: Db, ready: str, base: str, team: dict, connection: Connection
) -> None:
    """Another connection's evaluation is left out when one is named; another workspace's is never found."""
    sign_in("editor@example.com")
    mine = started(client, ready)
    other = a_connection(db, team["other"].id, "Theirs")
    a_set, version = frozen(db, other)
    theirs = evaluations.start(db, other.id, version.id, uuid.uuid4(), THREE, None, at())
    db.commit()
    set_id = ready.split("/task-sets/")[1].split("/")[0]

    def listed(**asked: Any) -> list[str]:
        return [e["id"] for e in client.get(f"{base}/evaluations", params=asked).json()["evaluations"]]

    assert listed() == [mine["id"]]
    assert listed(connection=str(connection.id)) == [mine["id"]]
    assert listed(connection=str(other.id)) == [] and listed(connection=str(uuid.uuid4())) == []
    assert listed(task_set=set_id, version=1) == [mine["id"]]
    assert listed(task_set=set_id, version=2) == [] and listed(task_set=str(a_set.id), version=1) == []
    for path in ("", "/tasks/1", "/download", f"/compare/{mine['id']}"):
        assert client.get(f"{base}/evaluations/{theirs.id}{path}").json() == NOT_FOUND
    assert client.post(f"{base}/evaluations/{theirs.id}/cancel").json() == NOT_FOUND
    assert client.get(f"{base}/evaluations/not-an-id").json() == NOT_FOUND


def test_an_evaluation_is_cancelled_and_an_interrupted_one_carried_on_by_editors(
    client: TestClient, sign_in: Callable, db: Db, jobs: RecordedJobs, ready: str, base: str
) -> None:
    """A queued one stops at once. Only an interrupted one is carried on, and it is sent again by name. Both
    are audited; a viewer may do neither."""
    sign_in("editor@example.com")
    first = started(client, ready)
    address = f"{base}/evaluations/{first['id']}"
    refused = client.post(f"{address}/carry-on")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "not_interrupted")
    sign_in("viewer@example.com")
    assert client.post(f"{address}/cancel").status_code == 403
    assert client.post(f"{address}/carry-on").status_code == 403
    sign_in("editor@example.com")
    stopped = client.post(f"{address}/cancel").json()
    assert (stopped["status"], stopped["stopped"]) == ("cancelled", "Cancelled.")
    assert client.post(f"{address}/cancel").json()["status"] == "cancelled"

    second = started(client, ready)
    address = f"{base}/evaluations/{second['id']}"
    assert evaluations.claim(db, uuid.UUID(second["id"]), at(-600), PATIENCE) is not None
    db.commit()
    assert client.get(address).json()["status"] == "interrupted"
    carried = client.post(f"{address}/carry-on")
    assert carried.status_code == 202 and jobs.sent[-1] == (EVALUATE, second["id"])
    jobs.down = True
    down = client.post(f"{address}/carry-on")
    assert (down.status_code, down.json()["error"]["code"]) == (503, "queue_unavailable")
    actions = db.scalars(select(AuditEntry.action).where(AuditEntry.action.like("evaluation.%"))).all()
    assert sorted(actions) == [
        "evaluation.cancelled",
        "evaluation.carried_on",
        "evaluation.started",
        "evaluation.started",
    ]


def test_an_evaluations_results_are_downloaded_without_solutions_and_the_download_is_recorded(
    client: TestClient, sign_in: Callable, db: Db, ready: str, base: str
) -> None:
    """One file: the version and its fingerprint, each solver's figures, every attempt with its SQL. Every
    member may; each download is audited."""
    sign_in("editor@example.com")
    new = started(client, ready, THREE[:2])
    carried_out(db, new["id"], {(1, 0): True, (1, 1): False}, not_judged=(2, 3))
    sign_in("viewer@example.com")
    answer = client.get(f"{base}/evaluations/{new['id']}/download")
    assert answer.status_code == 200 and answer.headers["content-type"].startswith("application/json")
    assert (
        answer.headers["content-disposition"] == f'attachment; filename="baseline-v1-evaluation-{new["id"][:8]}.json"'
    )
    said = answer.json()
    assert (said["task_set"], said["version"], said["fingerprint"], said["status"]) == (
        "Baseline",
        1,
        new["fingerprint"],
        "finished",
    )
    assert said["tasks"] == {"in_version": 3, "judged": 1, "not_judged": 2}
    assert [(s["show"], s["model"], s["solved"], s["attempted"]) for s in said["solvers"]] == [
        ("schema only", "small", 1, 1),
        ("schema with values", "small", 0, 1),
    ]
    first, second, _ = said["results"]
    assert (first["standing"], [a["sql"] for a in first["attempts"]]) == (
        "judged",
        ["SELECT 10 FROM written_by_a_solver", "SELECT 11 FROM written_by_a_solver"],
    )
    assert (second["standing"], second["attempts"]) == ("not_judged", [])
    assert second["not_judged_because"].startswith("Its data has changed")
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "evaluation.downloaded")).one()
    assert (entry.actor, entry.target, entry.details["version"]) == ("viewer@example.com", "Baseline", 1)


def test_two_finished_evaluations_of_one_version_are_compared_over_the_tasks_judged_in_both(
    client: TestClient, sign_in: Callable, db: Db, ready: str, base: str
) -> None:
    """Task 2 was not judged in the second evaluation, so it is left out of every pair's counts and said to
    be. Each task is shown once with every solver of both."""
    sign_in("editor@example.com")
    first = started(client, ready, THREE[:2])
    carried_out(db, first["id"], {(1, 0): True, (1, 1): True, (2, 0): True, (2, 1): True, (3, 0): False, (3, 1): True})
    second = started(client, ready, THREE[2:])
    carried_out(db, second["id"], {(1, 0): True, (3, 0): False}, not_judged=(2,))
    sign_in("viewer@example.com")

    said = client.get(f"{base}/evaluations/{first['id']}/compare/{second['id']}").json()
    assert (said["first"]["id"], said["second"]["id"], said["left_out"], said["same_graph"]) == (
        first["id"],
        second["id"],
        1,
        True,
    )
    assert said["pairs"] == [
        {"first": 0, "second": 0, "both": 1, "first_only": 0, "second_only": 0, "neither": 1},
        {"first": 1, "second": 0, "both": 1, "first_only": 1, "second_only": 0, "neither": 0},
    ]
    assert [
        (t["place"], t["first_standing"], t["second_standing"], t["first"], t["second"]) for t in said["tasks"]
    ] == [
        (1, "judged", "judged", [True, True], [True]),
        (2, "judged", "not_judged", [True, True], [None]),
        (3, "judged", "judged", [False, True], [False]),
    ]
    turned = client.get(f"{base}/evaluations/{second['id']}/compare/{first['id']}").json()
    assert turned["pairs"][1] == {"first": 0, "second": 1, "both": 1, "first_only": 0, "second_only": 1, "neither": 0}


def test_no_other_pair_of_evaluations_is_compared(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, ready: str, base: str
) -> None:
    """Not one with itself, not one that did not go to its end, not two of different versions: each says why."""
    sign_in("editor@example.com")
    first = started(client, ready)
    carried_out(db, first["id"], {})
    unfinished = started(client, ready)

    def refused(one: str, two: str) -> str:
        answer = client.get(f"{base}/evaluations/{one}/compare/{two}")
        assert (answer.status_code, answer.json()["error"]["code"]) == (409, "not_comparable"), answer.text
        return answer.json()["error"]["message"]

    assert "not compared with itself" in refused(first["id"], first["id"])
    assert "went to their end" in refused(first["id"], unfinished["id"])
    client.post(f"{base}/evaluations/{unfinished['id']}/cancel")
    assert "went to their end" in refused(unfinished["id"], first["id"])

    other_set, other_version = frozen(db, connection, name="Another")
    another = started(client, f"{base}/task-sets/{other_set.id}/versions/{other_version.number}")
    carried_out(db, another["id"], {})
    assert "different versions" in refused(first["id"], another["id"])
    assert client.get(f"{base}/evaluations/{first['id']}/compare/{uuid.uuid4()}").json() == NOT_FOUND


def test_an_evaluation_is_refused_at_the_limit_says_what_it_cost_and_a_stopped_one_is_carried_on(
    client: TestClient, sign_in: Callable, db: Db, connection: Connection, ready: str, base: str, jobs: RecordedJobs
) -> None:
    """Under a limit a solver whose model has no price is refused when the evaluation is started. Priced, it
    starts and says what it cost. Stopped at the limit, it is carried on only once the limit allows."""
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    workspace = connection.workspace_id
    sign_in("editor@example.com")
    cost.set_limit(db, workspace, "1", None, now)
    db.commit()
    refused = client.post(f"{ready}/evaluations", json={"solvers": THREE})
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "model_has_no_price")
    cost.set_price(db, "ollama", "small", "1", "0", "admin command", now - timedelta(days=1))
    db.commit()
    made = started(client, ready)
    address = f"{base}/evaluations/{made['id']}"
    assert (made["cost"]["requests"], made["cost"]["lines"], made["cost"]["for_each_accepted_task"]) == (0, [], None)

    mine = evaluations.claim(db, uuid.UUID(made["id"]), now, PATIENCE)
    of = {"workspace_id": workspace, "connection_id": connection.id, "kind": "evaluation", "record_id": mine.id}
    used = type("Used", (), dict(SMALL, requests=3, prompt_tokens=1_000_000, completion_tokens=0, unreported=0))
    cost.record(db, **of, used=[used], at=now)
    evaluations.finish(db, mine, now, "stopped", "Stopped before its next task.")
    db.commit()
    read = client.get(address).json()
    assert (read["status"], read["cost"]["cost"], read["cost"]["requests"]) == ("stopped", "1.00", 3)
    form = client.get(f"{ready}/evaluation-form").json()
    assert (form["can_start"], form["code"]) == (False, "cost_limit_reached")
    assert client.post(f"{ready}/evaluations", json={"solvers": THREE}).json()["error"]["code"] == "cost_limit_reached"
    over = client.post(f"{address}/carry-on")
    assert (over.status_code, over.json()["error"]["code"]) == (409, "cost_limit_reached")

    cost.set_limit(db, workspace, "3", None, now)
    db.commit()
    carried = client.post(f"{address}/carry-on")
    assert (carried.status_code, carried.json()["status"], carried.json()["stopped"]) == (202, "queued", "")
    assert jobs.sent[-1] == (EVALUATE, made["id"])
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "evaluation.carried_on")).one()
    assert entry.details["after"] == "stopped at the limit"
