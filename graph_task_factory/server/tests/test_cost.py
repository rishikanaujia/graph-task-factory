"""Cost through the API: what a workspace spent, who sets its limit, work refused at the limit, and stopped
work carried on."""

# The fixtures are test_runs' own, imported and then named as arguments.
# ruff: noqa: F811

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import cost, runs
from graph_task_factory.dal.models import AuditEntry, Connection, Run
from graph_task_factory.server.tests.conftest import RecordedJobs
from graph_task_factory.server.tests.test_runs import ASK, at, claimed, connection, ready, url  # noqa: F401
from graph_task_factory.utils.jobs import RUN_TASKS

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}


@dataclass(frozen=True)
class Used:
    provider: str
    model: str
    requests: int = 1
    prompt_tokens: int = 0
    completion_tokens: int = 0
    unreported: int = 0


def spend(
    db: Db, connection: Connection, *used: Used, kind: str = "run", record: uuid.UUID | None = None, when=None
) -> None:  # noqa: ANN001, F811
    of = {"workspace_id": connection.workspace_id, "connection_id": connection.id, "kind": kind}
    cost.record(db, **of, record_id=record or uuid.uuid4(), used=used, at=when or at())
    db.commit()


def price(db: Db, model: str = "small", sent: str = "1", received: str = "0", provider: str = "ollama") -> None:
    cost.set_price(db, provider, model, sent, received, "admin command", at() - timedelta(days=400))
    db.commit()


def test_every_member_reads_what_the_workspace_spent_this_month_and_before_with_what_is_not_in_it(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    connection: Connection,
    team: dict,
    ready: uuid.UUID,  # noqa: F811
) -> None:
    """A priced model and an unpriced one, a run and an edit, this month and an earlier one. Amounts are text;
    the total says how many requests it leaves out; the models the workspace uses that have no price are named."""
    address = f"/api/workspaces/{team['workspace'].id}/cost"
    price(db, "big", "2", "10", provider="litellm")
    spend(db, connection, Used("litellm", "big", 3, 1_000_000, 500_000), Used("ollama", "small", 4, 900, 90))
    spend(db, connection, Used("litellm", "big", 2, 500_000, 0, unreported=1), kind="edit")
    start, _ = cost.month_of(at())
    spend(db, connection, Used("litellm", "big", 1, 250_000, 0), when=start - timedelta(days=3))

    sign_in("viewer@example.com")
    found = client.get(address).json()
    assert (found["currency"], found["month"], found["limit"], found["limit_reached"]) == (
        "USD",
        f"{start:%Y-%m}",
        None,
        False,
    )
    assert found["spent"] == {
        "requests": 9,
        "sent": 1_500_900,
        "received": 500_090,
        "cost": "8.00",
        "unpriced": 4,
        "unreported": 1,
        "complete": False,
    }
    assert [(k["kind"], k["cost"], k["requests"]) for k in found["by_kind"]] == [
        ("run", "7.00", 7),
        ("edit", "1.00", 2),
    ]
    assert [(m["provider"], m["model"], m["cost"], m["unpriced"]) for m in found["by_model"]] == [
        ("litellm", "big", "8.00", 0),
        ("ollama", "small", "0.00", 4),
    ]
    earlier = found["earlier"]
    assert [(m["month"], m["cost"], m["complete"]) for m in earlier] == [
        (f"{start - timedelta(days=3):%Y-%m}", "0.50", True)
    ]
    assert [(p["provider"], p["model"], p["sent"], p["received"]) for p in found["prices"]] == [
        ("litellm", "big", "2.00", "10.00")
    ]
    assert found["no_price"] == [{"provider": "ollama", "model": "small"}]

    for person in ("editor@example.com", "owner@example.com"):
        sign_in(person)
        assert client.get(address).status_code == 200
    sign_in("outsider@example.com")
    assert client.get(address).json() == NOT_FOUND
    assert client.put(f"{address}/limit", json={"limit": "5"}).json() == NOT_FOUND
    assert client.get(f"/api/workspaces/{team['other'].id}/cost").json()["spent"]["requests"] == 0
    client.post("/api/auth/sign-out")
    assert (client.get(address).status_code, client.put(f"{address}/limit", json={"limit": "5"}).status_code) == (
        401,
        401,
    )


def test_only_an_owner_sets_the_limit_and_each_change_is_in_the_audit_log(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    """An editor is refused. An owner sets it, changes it and removes it; what is not an amount is refused;
    setting it to what it is writes no entry."""
    address = f"/api/workspaces/{team['workspace'].id}/cost/limit"
    sign_in("editor@example.com")
    assert client.put(address, json={"limit": "5"}).status_code == 403
    sign_in("owner@example.com")
    assert client.put(address, json={"limit": "25.5"}).json()["limit"] == "25.50"
    assert client.put(address, json={"limit": "25.50"}).json()["limit"] == "25.50"
    for bad in ("-1", "plenty", "1e12"):
        refused = client.put(address, json={"limit": bad})
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_limit")
    assert client.put(address, json={}).status_code == 422
    assert client.put(address, json={"limit": "0"}).json()["limit_reached"] is True
    assert client.put(address, json={"limit": None}).json()["limit"] is None
    entries = db.scalars(
        select(AuditEntry).where(AuditEntry.action == "workspace.cost_limit_changed").order_by(AuditEntry.at)
    ).all()
    assert [(e.details["was"], e.details["limit"]) for e in entries] == [
        (None, "25.50"),
        ("25.50", "0.00"),
        ("0.00", None),
    ]
    assert {(e.actor, e.target, e.details["currency"]) for e in entries} == {
        ("owner@example.com", "monthly limit", "USD")
    }


def test_a_run_is_refused_once_the_limit_is_reached_and_under_a_limit_when_a_model_has_no_price(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    connection: Connection,
    url: str,
    ready: uuid.UUID,
    jobs: RecordedJobs,  # noqa: F811
) -> None:
    """With no limit an unpriced model is used freely. With one it is refused, naming the model; priced, the run
    may start until the month's cost reaches the limit; the form and the route give the same reason."""
    sign_in("editor@example.com")
    assert client.get(f"{url}/readiness").json()["can_start"] is True
    cost.set_limit(db, connection.workspace_id, "5", None, at())
    db.commit()

    def refusal() -> str:
        form, answer = client.get(f"{url}/readiness").json(), client.post(url, json=ASK)
        assert (answer.status_code, form["can_start"]) == (409, False)
        assert (form["code"], form["reason"]) == (answer.json()["error"]["code"], answer.json()["error"]["message"])
        return form["code"]

    assert refusal() == "model_has_no_price"
    assert "no price is set for ollama small" in client.get(f"{url}/readiness").json()["reason"]
    price(db)
    spend(db, connection, Used("ollama", "small", 1, 5_000_000))
    assert refusal() == "cost_limit_reached"
    assert (
        "limit for the month is 5.00 USD, and 5.00 USD has been spent"
        in client.get(f"{url}/readiness").json()["reason"]
    )
    assert jobs.sent == [] and db.scalars(select(Run)).all() == []
    cost.set_limit(db, connection.workspace_id, "5.01", None, at())
    db.commit()
    assert client.post(url, json=ASK).status_code == 202


def test_a_run_says_what_it_cost_by_model_and_for_each_accepted_task_only_when_all_of_it_is_known(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    connection: Connection,
    url: str,
    ready: uuid.UUID,  # noqa: F811
) -> None:
    """A run with no usage yet costs nothing known. With lines it gives each model's; a request that could not be
    costed makes the total incomplete, and then no figure for each accepted task is given."""
    sign_in("editor@example.com")
    run_id = client.post(url, json=ASK).json()["id"]
    empty = client.get(f"{url}/{run_id}").json()["cost"]
    assert (empty["requests"], empty["cost"], empty["lines"], empty["for_each_accepted_task"]) == (0, "0.00", [], None)
    price(db, "small", "2", "0")
    spend(db, connection, Used("ollama", "small", 6, 3_000_000, 10), record=uuid.UUID(run_id))
    spend(db, connection, Used("ollama", "small", 2, 1_000_000, 10), record=uuid.UUID(run_id))
    found = client.get(f"{url}/{run_id}").json()["cost"]
    assert (found["currency"], found["cost"], found["requests"], found["complete"]) == ("USD", "8.00", 8, True)
    assert [(line["provider"], line["model"], line["requests"], line["cost"]) for line in found["lines"]] == [
        ("ollama", "small", 8, "8.00")
    ]
    assert found["for_each_accepted_task"] is None, "no task was accepted"
    spend(db, connection, Used("litellm", "unpriced", 1, 10, 10), record=uuid.UUID(run_id))
    partly = client.get(f"{url}/{run_id}").json()["cost"]
    assert (partly["cost"], partly["unpriced"], partly["complete"]) == ("8.00", 1, False)


def test_a_run_stopped_at_the_limit_is_carried_on_once_the_limit_allows_and_holds_no_place_meanwhile(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    connection: Connection,
    url: str,
    ready: uuid.UUID,
    jobs: RecordedJobs,  # noqa: F811
) -> None:
    """Stopped: it reads so with its reason. While the limit is reached carrying on is refused for the limit's
    reason. Raised: it is queued again and sent. Had another run started meanwhile, it waits for that one."""
    price(db)
    sign_in("editor@example.com")
    run_id = client.post(url, json=ASK).json()["id"]
    mine = claimed(db, run_id)
    runs.finish(db, mine, at(), "stopped", "Stopped before its next task.")
    cost.set_limit(db, connection.workspace_id, "1", None, at())
    spend(db, connection, Used("ollama", "small", 1, 1_000_000), record=uuid.UUID(run_id))
    read = client.get(f"{url}/{run_id}").json()
    assert (read["status"], read["stopped"], read["finished_at"] is not None) == (
        "stopped",
        "Stopped before its next task.",
        True,
    )

    refused = client.post(f"{url}/{run_id}/carry-on")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "cost_limit_reached")
    cost.set_limit(db, connection.workspace_id, "2", None, at())
    db.commit()

    # A stopped run gave up its place: another may start, and then this one waits for it.
    other = client.post(url, json=ASK).json()["id"]
    waiting = client.post(f"{url}/{run_id}/carry-on")
    assert (waiting.status_code, waiting.json()["error"]["code"]) == (409, "already_running")
    assert client.post(f"{url}/{other}/cancel").json()["status"] == "cancelled"

    carried = client.post(f"{url}/{run_id}/carry-on")
    assert carried.status_code == 202
    assert (carried.json()["status"], carried.json()["stopped"], carried.json()["finished_at"]) == ("queued", "", None)
    assert jobs.sent[-1] == (RUN_TASKS, run_id)
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "run.carried_on")).one()
    assert entry.details["after"] == "stopped at the limit"
    assert runs.claim(db, uuid.UUID(run_id), at(), runs.RunPatience()) is not None, "a runner can take it"
    again = client.post(f"{url}/{run_id}/carry-on")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "not_interrupted")

    sign_in("viewer@example.com")
    assert client.post(f"{url}/{run_id}/carry-on").status_code == 403


def test_a_stopped_run_that_cannot_be_queued_again_is_failed_and_says_so(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    url: str,
    ready: uuid.UUID,
    jobs: RecordedJobs,  # noqa: F811
) -> None:
    """The queue is down when a stopped run is carried on: it does not stay queued with nobody told."""
    sign_in("editor@example.com")
    run_id = client.post(url, json=ASK).json()["id"]
    runs.finish(db, claimed(db, run_id), at(), "stopped", "Stopped before its next task.")
    db.commit()
    jobs.down = True
    down = client.post(f"{url}/{run_id}/carry-on")
    assert (down.status_code, down.json()["error"]["code"]) == (503, "queue_unavailable")
    assert client.get(f"{url}/{run_id}").json()["status"] == "failed"
