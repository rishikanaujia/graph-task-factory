"""A workspace's models through the API: what is offered, what is chosen, the local-only rule, and what a run uses."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, runs, workspace_settings
from graph_task_factory.dal.models import AuditEntry, Connection, Run
from graph_task_factory.server.tests.conftest import RecordedJobs
from graph_task_factory.utils.jobs import REFRESH_MODELS, RUN_TASKS
from graph_task_factory.utils.personal_data import PersonalDataSettings

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
LOCAL = {"provider": "ollama", "model": "small", "local": True}
BIG = {"provider": "litellm", "model": "big"}


def at() -> datetime:
    return datetime.now(UTC)


def url(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}/settings/models"


@pytest.fixture
def offered(db: Db) -> None:
    """A runner has started: every role on the local model, and both providers have listed their models."""
    runs.report_models(db, dict.fromkeys(("designer", "author", "solver", "describer"), LOCAL), at())
    runs.report_offers(
        db,
        [
            {"provider": "ollama", "local": True, "models": ["small", "smaller"], "problem": ""},
            {"provider": "litellm", "local": False, "models": ["big", "bigger"], "problem": ""},
        ],
        at(),
    )
    db.commit()


def roles(answer: Any) -> dict[str, tuple]:
    return {r["role"]: (r["provider"], r["model"], r["local"], r["chosen"]) for r in answer.json()["roles"]}


def test_every_member_reads_the_models_and_what_is_offered(
    client: TestClient, sign_in: Callable, team: dict, offered: None
) -> None:
    """With nothing chosen, each role has the installation's model. Each provider's models are listed, with
    whether its prompts stay here."""
    sign_in("viewer@example.com")
    read = client.get(url(team))
    assert read.status_code == 200, read.text
    assert roles(read) == dict.fromkeys(("designer", "author", "solver", "describer"), ("ollama", "small", True, False))
    body = read.json()
    assert body["local_only"] is False and len(body["installation"]) == 4
    offers = {o["provider"]: (o["local"], o["models"], o["problem"]) for o in body["offers"]}
    assert offers == {"litellm": (False, ["big", "bigger"], ""), "ollama": (True, ["small", "smaller"], "")}


def test_an_owner_chooses_a_model_for_a_role_and_gives_one_back(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None
) -> None:
    """The author gets the gateway's model and is no longer local. Given as null it goes back to the
    installation's. Each change is audited with the names chosen; saving the same again writes nothing."""
    sign_in("owner@example.com")
    chosen = client.put(url(team), json={"roles": {"author": BIG}, "local_only": False})
    assert chosen.status_code == 200, chosen.text
    assert roles(chosen)["author"] == ("litellm", "big", False, True)
    assert roles(chosen)["solver"] == ("ollama", "small", True, False)
    assert client.put(url(team), json={"roles": {"author": BIG}, "local_only": False}).status_code == 200

    back = client.put(url(team), json={"roles": {"author": None}, "local_only": False})
    assert roles(back)["author"] == ("ollama", "small", True, False)
    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "workspace.model_settings_changed")).all()
    assert [(e.actor, e.details) for e in sorted(entries, key=lambda e: e.at)] == [
        ("owner@example.com", {"roles": {"author": "litellm big"}, "local_only": False}),
        ("owner@example.com", {"roles": {}, "local_only": False}),
    ]


def test_a_choice_that_is_not_offered_is_refused_and_nothing_is_saved(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None
) -> None:
    """A model the provider does not list, a provider there is none of, a role that is not one, and a provider
    whose models are not known: each says why."""
    sign_in("owner@example.com")
    runs.report_offers(
        db, [{"provider": "litellm", "local": False, "models": [], "problem": "It did not answer."}], at()
    )
    db.commit()
    for wanted, says in [
        ({"author": {"provider": "ollama", "model": "huge"}}, "'huge' is not among the models offered for the author"),
        ({"author": {"provider": "elsewhere", "model": "x"}}, "no provider called 'elsewhere'"),
        ({"reviewer": {"provider": "ollama", "model": "small"}}, "'reviewer' is not a role"),
        ({"author": BIG}, "What that provider offers is not known: It did not answer."),
    ]:
        refused = client.put(url(team), json={"roles": wanted, "local_only": False})
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_models"), wanted
        assert says in refused.json()["error"]["message"]
    assert (
        client.put(url(team), json={"roles": {"author": {"provider": "ollama"}}, "local_only": False}).status_code
        == 422
    )
    assert workspace_settings.run_settings(db, team["workspace"].id).role_models == {}
    assert db.scalar(select(AuditEntry).where(AuditEntry.action == "workspace.model_settings_changed")) is None


def test_keeping_everything_local_refuses_a_choice_that_is_not_and_is_refused_while_one_is_not(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None
) -> None:
    """The rule cannot be turned on while a role uses the gateway, and with it on a role cannot be given the
    gateway's model. The describer decides nothing and does not count."""
    sign_in("owner@example.com")
    assert client.put(url(team), json={"roles": {"solver": BIG}, "local_only": False}).status_code == 200
    on = client.put(url(team), json={"roles": {"solver": BIG}, "local_only": True})
    assert (on.status_code, on.json()["error"]["code"]) == (422, "invalid_models")
    assert "every role needs a local model. The solver would use one that is not." in on.json()["error"]["message"]
    assert client.get(url(team)).json()["local_only"] is False

    kept = client.put(url(team), json={"roles": {"describer": BIG}, "local_only": True})
    assert kept.status_code == 200 and kept.json()["local_only"] is True
    assert roles(kept)["solver"] == ("ollama", "small", True, False)
    refused = client.put(url(team), json={"roles": {"author": BIG}, "local_only": True})
    assert refused.status_code == 422 and "The author would use one that is not." in refused.json()["error"]["message"]


def test_only_owners_change_the_models_or_ask_for_them_to_be_listed_again(
    client: TestClient, sign_in: Callable, team: dict, offered: None, jobs: RecordedJobs
) -> None:
    body = {"roles": {"author": BIG}, "local_only": False}
    assert client.get(url(team)).status_code == 401
    for who in ("editor@example.com", "viewer@example.com"):
        sign_in(who)
        assert client.put(url(team), json=body).status_code == 403
        assert client.post(f"{url(team)}/refresh").status_code == 403
    sign_in("outsider@example.com")
    assert [client.get(url(team)).json(), client.put(url(team), json=body).json()] == [NOT_FOUND, NOT_FOUND]
    assert jobs.sent == []

    sign_in("owner@example.com")
    asked = client.post(f"{url(team)}/refresh")
    assert asked.status_code == 202 and jobs.sent == [(REFRESH_MODELS, "models")]
    jobs.down = True
    down = client.post(f"{url(team)}/refresh")
    assert (down.status_code, down.json()["error"]["code"]) == (503, "queue_unavailable")


def a_connection_with_a_graph(db: Db, team: dict) -> Connection:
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
    db.flush()
    build = builds.claim(db, builds.start(db, made.id, ["orders"], None, at(), builds.BuildPatience()).id, at())
    report = {"counts": {"tables": 1}, "personal_data_settings": PersonalDataSettings().as_data()}
    builds.finish(db, build, at(), "succeeded", snapshot="s-1", report=report, decisions={})
    db.commit()
    return made


def test_a_run_is_started_with_the_workspaces_models_and_records_them(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None, jobs: RecordedJobs
) -> None:
    """Readiness shows the workspace's choice and where each role's prompts go. The run keeps the models it
    was started with, whatever is chosen afterwards."""
    connection = a_connection_with_a_graph(db, team)
    base = f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/runs"
    sign_in("owner@example.com")
    client.put(url(team), json={"roles": {"author": BIG}, "local_only": False})
    ready = client.get(f"{base}/readiness").json()
    assert ready["can_start"] is True
    shown = {r["role"]: (r["model"], r["local"], r["chosen"]) for r in ready["roles"]}
    assert (shown["author"], shown["solver"]) == (("big", False, True), ("small", True, False))

    started = client.post(base, json={"count": 2, "shapes": ["filter"]})
    assert started.status_code == 202, started.text
    run = db.get(Run, uuid.UUID(started.json()["id"]))
    assert run.asked["models"] == {
        "author": BIG,
        "describer": {"provider": "ollama", "model": "small"},
        "designer": {"provider": "ollama", "model": "small"},
        "solver": {"provider": "ollama", "model": "small"},
    }
    assert jobs.sent == [(RUN_TASKS, started.json()["id"])]
    client.put(url(team), json={"roles": {}, "local_only": False})
    db.expire_all()
    assert db.get(Run, run.id).asked["models"]["author"] == BIG
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "run.started")).one()
    assert entry.details["models"]["author"] == "litellm big" and "models" not in entry.details["asked"]


def test_a_workspace_that_keeps_everything_local_starts_no_run_with_a_model_that_is_not(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None
) -> None:
    """The installation's own model for a role moves to the gateway after the rule was turned on: readiness
    says which role, and starting is refused with the same words."""
    connection = a_connection_with_a_graph(db, team)
    base = f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/runs"
    sign_in("owner@example.com")
    assert client.put(url(team), json={"roles": {}, "local_only": True}).status_code == 200
    assert client.get(f"{base}/readiness").json()["can_start"] is True
    runs.report_models(db, {"solver": {"provider": "litellm", "model": "big", "local": False}}, at())
    db.commit()
    ready = client.get(f"{base}/readiness").json()
    assert (ready["can_start"], ready["code"]) == (False, "not_local")
    assert "the solver would use a model that does not" in ready["reason"]
    refused = client.post(base, json={"count": 2, "shapes": ["filter"]})
    assert (refused.status_code, refused.json()["error"]) == (409, {"code": "not_local", "message": ready["reason"]})
    assert db.scalar(select(Run)) is None


def test_a_provider_the_runner_has_not_reported_is_not_taken_as_local(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None
) -> None:
    """A choice kept from before, of a provider no longer listed: its prompts are not assumed to stay here."""
    workspace_settings.set_run_settings(
        db,
        team["workspace"].id,
        workspace_settings.RunSettings(role_models={"author": {"provider": "gone", "model": "x"}}),
        None,
        at(),
    )
    db.commit()
    sign_in("viewer@example.com")
    assert roles(client.get(url(team)))["author"] == ("gone", "x", False, True)


def defaults_url(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}/settings/run-defaults"


EVERY_SHAPE = ["filter", "join", "aggregate", "ranking"]


def test_a_workspace_with_nothing_set_starts_a_run_as_the_installation_has_it(
    client: TestClient, sign_in: Callable, team: dict
) -> None:
    sign_in("viewer@example.com")
    assert client.get(defaults_url(team)).json() == {
        "count": 6,
        "shapes": EVERY_SHAPE,
        "max_joins": 3,
        "repairs": 2,
        "max_tasks": 50,
        "set_by_workspace": False,
    }


def test_an_owner_sets_what_a_run_starts_with_and_the_start_form_is_given_it(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None
) -> None:
    """Shapes are kept in the engine's order, each once. Readiness returns them for the form. The models and
    the local-only rule chosen before are untouched, and choosing models afterwards leaves these."""
    connection = a_connection_with_a_graph(db, team)
    sign_in("owner@example.com")
    client.put(url(team), json={"roles": {"author": BIG}, "local_only": False})
    wanted = {"count": 12, "shapes": ["ranking", "filter", "ranking"], "max_joins": 1, "repairs": 0}
    saved = client.put(defaults_url(team), json=wanted)
    assert saved.status_code == 200, saved.text
    kept = {"count": 12, "shapes": ["filter", "ranking"], "max_joins": 1, "repairs": 0}
    assert saved.json() == kept | {"max_tasks": 50, "set_by_workspace": True}
    assert roles(client.get(url(team)))["author"] == ("litellm", "big", False, True)
    client.put(url(team), json={"roles": {}, "local_only": False})
    assert client.get(defaults_url(team)).json()["count"] == 12

    ready = client.get(f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/runs/readiness").json()
    assert ready["defaults"] == kept and ready["local_only"] is False
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "workspace.run_defaults_changed")).one()
    assert (entry.actor, entry.details) == ("owner@example.com", kept)
    assert client.put(defaults_url(team), json=wanted).status_code == 200
    assert len(db.scalars(select(AuditEntry).where(AuditEntry.action == "workspace.run_defaults_changed")).all()) == 1


def test_run_defaults_out_of_bounds_are_refused_and_only_owners_set_them(
    client: TestClient, sign_in: Callable, db: Db, team: dict
) -> None:
    good = {"count": 5, "shapes": ["filter"], "max_joins": 2, "repairs": 2}
    assert client.get(defaults_url(team)).status_code == 401
    for who in ("editor@example.com", "viewer@example.com"):
        sign_in(who)
        assert client.put(defaults_url(team), json=good).status_code == 403
    sign_in("outsider@example.com")
    assert client.get(defaults_url(team)).json() == NOT_FOUND
    sign_in("owner@example.com")
    too_many = client.put(defaults_url(team), json=good | {"count": 51})
    assert (too_many.status_code, too_many.json()["error"]["code"]) == (422, "invalid_run_defaults")
    for wrong in ({"count": 0}, {"shapes": []}, {"shapes": ["pivot"]}, {"max_joins": 4}, {"repairs": -1}):
        assert client.put(defaults_url(team), json=good | wrong).json()["error"]["code"] == "invalid_request", wrong
    assert client.get(defaults_url(team)).json()["set_by_workspace"] is False


def test_a_run_may_do_a_role_with_another_model_than_the_workspaces(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None
) -> None:
    """The run's own choice is laid over the workspace's for that run only, checked against what is offered,
    and named in the audit entry. The workspace's choice is as it was."""
    connection = a_connection_with_a_graph(db, team)
    base = f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/runs"
    sign_in("editor@example.com")
    ask = {"count": 2, "shapes": ["filter"]}
    for own, says in [
        ({"solver": {"provider": "ollama", "model": "huge"}}, "'huge' is not among the models offered for the solver"),
        ({"judge": {"provider": "ollama", "model": "small"}}, "'judge' is not a role"),
    ]:
        refused = client.post(base, json=ask | {"models": own})
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_models")
        assert says in refused.json()["error"]["message"]
    assert db.scalar(select(Run)) is None

    started = client.post(
        base, json=ask | {"models": {"solver": {"provider": "ollama", "model": "smaller"}, "author": None}}
    )
    assert started.status_code == 202, started.text
    run = db.get(Run, uuid.UUID(started.json()["id"]))
    assert run.asked["models"]["solver"] == {"provider": "ollama", "model": "smaller"}
    assert run.asked["models"]["author"] == {"provider": "ollama", "model": "small"}
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "run.started")).one()
    assert entry.details["own_models"] == ["solver"] and entry.details["models"]["solver"] == "ollama smaller"
    assert roles(client.get(url(team)))["solver"] == ("ollama", "small", True, False)


def test_a_run_does_not_get_round_a_workspace_that_keeps_everything_local(
    client: TestClient, sign_in: Callable, db: Db, team: dict, offered: None
) -> None:
    """With the rule on, a run that names a gateway model for a role that decides is refused; for the
    describer, which decides nothing, it is not."""
    connection = a_connection_with_a_graph(db, team)
    base = f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/runs"
    sign_in("owner@example.com")
    assert client.put(url(team), json={"roles": {}, "local_only": True}).status_code == 200
    ask = {"count": 2, "shapes": ["filter"]}
    refused = client.post(base, json=ask | {"models": {"author": BIG}})
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_models")
    assert "the author would use a model that does not" in refused.json()["error"]["message"]
    assert db.scalar(select(Run)) is None
    assert client.post(base, json=ask | {"models": {"describer": BIG}}).status_code == 202
