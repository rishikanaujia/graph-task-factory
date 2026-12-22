"""Every route under a workspace, walked from the API's own description (docs/product/R8.md).

Four things are held for every route there is, so that a new route which
forgets one fails here:

- **No session:** 401.
- **Not a member:** exactly what a workspace that does not exist answers, for the same request.
- **Another workspace's records:** an id that is real in a workspace the caller is not in answers exactly as
  an id that does not exist, when sent under the caller's own workspace.
- **Roles:** a viewer changes nothing; an editor changes nothing that is an owner's.

A route that changes something is named in `OWNERS` or `EDITORS` below. One that is in neither fails the
test: decide whose it is.
"""

# The fixtures are other tests' own, imported and then named as arguments.
# ruff: noqa: F811

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import data_checks, evaluations, task_edits
from graph_task_factory.dal.models import AuditEntry, Invitation, Run, Task, TaskSetVersionItem
from graph_task_factory.server.graphs import unavailable
from graph_task_factory.server.tests.conftest import StandInReader
from graph_task_factory.server.tests.test_evaluations import THREE, frozen, runner
from graph_task_factory.server.tests.test_runs import graph
from graph_task_factory.server.tests.test_task_sets import a_connection, at

BASE = "/api/workspaces/{workspace_id}"

# Routes that change something and are an owner's alone. Everything else that changes something is an editor's.
OWNERS = {
    "POST /invitations",
    "DELETE /invitations/{invitation_id}",
    "DELETE /members/{user_id}",
    "PUT /members/{user_id}",
    "PUT /settings/models",
    "PUT /settings/personal-data",
    "PUT /settings/run-defaults",
    "PUT /cost/limit",
}
EDITORS = {
    "POST /connections",
    "DELETE /connections/{connection_id}",
    "PATCH /connections/{connection_id}",
    "POST /connections/{connection_id}/builds",
    "POST /connections/{connection_id}/builds/{build_id}/cancel",
    "POST /connections/{connection_id}/data-checks",
    "PUT /connections/{connection_id}/graph/columns/decision",
    "PUT /connections/{connection_id}/graph/descriptions/decision",
    "POST /connections/{connection_id}/graph/joins",
    "PUT /connections/{connection_id}/graph/joins/decision",
    "PUT /connections/{connection_id}/graph/notes",
    "POST /connections/{connection_id}/runs",
    "POST /connections/{connection_id}/runs/{run_id}/cancel",
    "POST /connections/{connection_id}/runs/{run_id}/carry-on",
    "PUT /connections/{connection_id}/scope",
    "POST /connections/{connection_id}/tests",
    "POST /evaluations/{evaluation_id}/cancel",
    "POST /evaluations/{evaluation_id}/carry-on",
    "POST /settings/models/refresh",
    "POST /task-sets",
    "DELETE /task-sets/{set_id}",
    "PATCH /task-sets/{set_id}",
    "POST /task-sets/{set_id}/freeze",
    "PUT /task-sets/{set_id}/tasks",
    "DELETE /task-sets/{set_id}/tasks/{task_id}",
    "POST /task-sets/{set_id}/versions/{number}/evaluations",
    "POST /tasks/{task_id}/data-check",
    "POST /tasks/{task_id}/edits",
    "POST /tasks/{task_id}/edits/{edit_id}/withdraw",
    "POST /tasks/{task_id}/revalidation",
    "PUT /tasks/{task_id}/review",
    "POST /tasks/{task_id}/revisions/{number}/restore",
}
# Reads that are an owner's alone.
OWNER_READS = {"GET /audit"}

# A body for each route whose schema alone does not say what passes its own checks.
BODIES: dict[str, dict[str, Any]] = {
    "POST /connections": {
        "name": "Another",
        "type": "postgresql",
        "host": "db.example.com",
        "port": 5432,
        "database": "shop",
        "account": "reader",
        "password": "a password for a database",
    },
    "PUT /connections/{connection_id}/scope": {"tables": ["orders"]},
    "PUT /connections/{connection_id}/graph/columns/decision": {
        "table": "orders",
        "column": "note",
        "decision": "excluded",
    },
    "POST /connections/{connection_id}/runs": {"count": 2, "shapes": ["filter"], "max_joins": 1},
    "POST /invitations": {"email": "new@example.com", "role": "viewer"},
    "PUT /members/{user_id}": {"role": "viewer"},
    "PUT /cost/limit": {"limit": "5"},
    "PUT /task-sets/{set_id}/tasks": {"task_ids": ["00000000-0000-4000-8000-000000000001"]},
    "PUT /tasks/{task_id}/review": {"revision": 1, "decision": "approved"},
    "POST /tasks/{task_id}/edits": {"revision": 1, "title": "T", "question": "How many?", "sql": "SELECT 1"},
    "POST /task-sets/{set_id}/versions/{number}/evaluations": {"solvers": THREE},
    "PUT /settings/run-defaults": {"count": 3, "shapes": ["filter"], "max_joins": 1, "repairs": 1},
    "PUT /settings/personal-data": {
        "detect": True,
        "name_words": [],
        "by_values": True,
        "hide_names": False,
        "join_keys": False,
    },
}


@pytest.fixture
def held(client: TestClient, sign_in: Callable, db: Db, team: dict) -> SimpleNamespace:
    """A workspace holding one of everything a route can name, and the ids of each."""
    workspace = team["workspace"]
    connection = a_connection(db, workspace.id)
    runner(db)
    build_id = graph(db, connection)
    a_set, version = frozen(db, connection)
    task_id = db.scalar(select(TaskSetVersionItem.task_id).where(TaskSetVersionItem.version_id == version.id))
    task = db.get(Task, task_id)
    # The helper's runs are asked for a count alone; one read through the API has all a run is asked for.
    for run in db.scalars(select(Run)):
        run.asked = {"count": 3, "shapes": ["filter"], "max_joins": 1, "repairs": 1}
    edit = task_edits.start(
        db, task, 1, "T", "Q?", "SELECT 1", None, at(), task_edits.EditPatience(), build_id=build_id
    )
    check = data_checks.start(db, connection.id, None, at(), data_checks.CheckPatience(), build_id=build_id)
    evaluation = evaluations.start(db, connection.id, version.id, build_id, THREE, None, at())
    other = evaluations.start(db, a_connection(db, workspace.id, "Second").id, version.id, build_id, THREE, None, at())
    db.commit()
    sign_in("owner@example.com")
    assert (
        client.post(
            f"/api/workspaces/{workspace.id}/invitations", json={"email": "x@example.com", "role": "viewer"}
        ).status_code
        == 201
    )
    invitation = db.scalar(select(Invitation.id))
    client.post("/api/auth/sign-out")
    ids = {
        "workspace_id": workspace.id,
        "connection_id": connection.id,
        "build_id": build_id,
        "check_id": check.id,
        "run_id": task.run_id,
        "task_id": task.id,
        "edit_id": edit.id,
        "set_id": a_set.id,
        "number": 1,
        "place": 1,
        "other": 1,
        "evaluation_id": evaluation.id,
        "other_id": other.id,
        "invitation_id": invitation,
        # The owner: a member may take themselves out, so the person named is never the one asking.
        "user_id": team["owner"].id,
    }
    return SimpleNamespace(ids=ids, other=team["other"])


def routes(client: TestClient) -> Iterator[tuple[str, str, str, dict[str, Any] | None]]:
    """Every route under a workspace, as its method, its name ("PUT /cost/limit"), its path and a body."""
    described = client.get("/api/openapi.json").json()
    schemas = described["components"]["schemas"]
    for path, operations in sorted(described["paths"].items()):
        if not path.startswith(BASE):
            continue
        for method, operation in sorted(operations.items()):
            name = f"{method.upper()} {path[len(BASE) :]}".rstrip()
            body = None
            if "requestBody" in operation:
                wanted = operation["requestBody"]["content"]["application/json"]["schema"]
                body = BODIES.get(name, _example(wanted, schemas))
            yield method.upper(), name, path, body


def _example(schema: dict[str, Any], schemas: dict[str, Any]) -> Any:
    """Something of the shape a schema asks for: only what is required, each the plainest value of its kind."""
    if "$ref" in schema:
        return _example(schemas[schema["$ref"].rsplit("/", 1)[1]], schemas)
    for several in ("anyOf", "oneOf", "allOf"):
        if several in schema:
            first = next(s for s in schema[several] if s.get("type") != "null")
            return _example(first, schemas)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if kind == "object":
        properties = schema.get("properties", {})
        return {key: _example(properties[key], schemas) for key in schema.get("required", [])}
    if kind == "array":
        return []
    if kind == "integer":
        return max(1, int(schema.get("minimum", 1)))
    if kind == "boolean":
        return False
    if schema.get("format") == "uuid":
        return str(uuid.uuid4())
    return "x" * max(1, int(schema.get("minLength", 1)))


def filled(path: str, ids: dict[str, Any]) -> str:
    return re.sub(r"\{(\w+)\}", lambda found: str(ids[found.group(1)]), path)


def answered(client: TestClient, method: str, url: str, body: dict[str, Any] | None) -> tuple[int, Any]:
    response = client.request(method, url, json=body)
    kind = response.headers.get("content-type", "")
    return response.status_code, (response.json() if kind.startswith("application/json") else response.content)


def test_every_route_that_changes_something_is_an_owners_or_an_editors(client: TestClient) -> None:
    """The two lists above name every route that changes something, and nothing that is not a route."""
    changing = {name for method, name, _, _ in routes(client) if method != "GET"}
    assert not (OWNERS & EDITORS)
    assert changing - OWNERS - EDITORS == set(), "a new route that changes something: say whose it is"
    assert (OWNERS | EDITORS) - changing == set(), "a route named above is no longer there"
    reads = {name for method, name, _, _ in routes(client) if method == "GET"}
    assert reads >= OWNER_READS and len(changing) + len(reads) > 80


def test_without_a_session_every_route_answers_401(client: TestClient, held: SimpleNamespace) -> None:
    """Nobody signed in: no route says anything else, whatever is asked of it."""
    for method, name, path, body in routes(client):
        status, _ = answered(client, method, filled(path, held.ids), body)
        assert status == 401, name


def test_a_workspace_a_person_is_not_in_answers_as_one_that_does_not_exist(
    client: TestClient, sign_in: Callable, db: Db, held: SimpleNamespace
) -> None:
    """A member of another workspace sends every request, with real ids, to the workspace they are not in, and
    then to one that does not exist. The two answers are the same, and nothing is changed."""
    sign_in("outsider@example.com")
    entries = db.query(AuditEntry).count()
    nowhere = held.ids | {"workspace_id": uuid.uuid4()}
    for method, name, path, body in routes(client):
        real = answered(client, method, filled(path, held.ids), body)
        none = answered(client, method, filled(path, nowhere), body)
        assert real == none, name
        assert real[0] in (404, 422), name
    assert db.query(AuditEntry).count() == entries


def test_another_workspaces_records_answer_as_records_that_do_not_exist(
    client: TestClient, sign_in: Callable, db: Db, held: SimpleNamespace
) -> None:
    """An owner of another workspace names their own workspace and this one's real ids: a connection, a run, a
    task, an edit, a set, an evaluation, an invitation, a member. Each answers as an id nobody has, and
    nothing is changed."""
    sign_in("outsider@example.com")
    entries = db.query(AuditEntry).count()
    mine = {"workspace_id": held.other.id}
    made_up = {key: (uuid.uuid4() if isinstance(value, uuid.UUID) else value) for key, value in held.ids.items()}
    walked = 0
    for method, name, path, body in routes(client):
        if set(re.findall(r"\{(\w+)\}", path)) <= {"workspace_id"}:
            continue
        walked += 1
        real = answered(client, method, filled(path, held.ids | mine), body)
        none = answered(client, method, filled(path, made_up | mine), body)
        assert real == none, name
        assert real[0] in (404, 422), name
    assert walked > 60 and db.query(AuditEntry).count() == entries


def test_ids_in_a_body_or_a_query_are_confined_to_the_workspace_too(
    client: TestClient, sign_in: Callable, db: Db, held: SimpleNamespace
) -> None:
    """Where a request names a record outside its path: a set made for another workspace's connection, another
    workspace's tasks added to one's own set, lists narrowed by another workspace's connection or set."""
    sign_in("outsider@example.com")
    base = f"/api/workspaces/{held.other.id}"
    theirs, nobodys = str(held.ids["connection_id"]), str(uuid.uuid4())

    def same(method: str, url: Callable[[str], str], body: Callable[[str], dict[str, Any] | None]) -> tuple[int, Any]:
        real = answered(client, method, url(theirs), body(theirs))
        assert real == answered(client, method, url(nobodys), body(nobodys)), url(theirs)
        return real

    made = same("POST", lambda _: f"{base}/task-sets", lambda c: {"connection_id": c, "name": "Mine", "note": ""})
    assert made[0] in (404, 409, 422)
    assert same("GET", lambda c: f"{base}/tasks?connection={c}", lambda _: None)[1]["tasks"] == []
    assert same("GET", lambda c: f"{base}/evaluations?connection={c}", lambda _: None)[1]["evaluations"] == []
    their_set, nobodys_set = str(held.ids["set_id"]), str(uuid.uuid4())
    listed = [
        answered(client, "GET", f"{base}/evaluations?task_set={s}&version=1", None) for s in (their_set, nobodys_set)
    ]
    assert listed[0] == listed[1] and listed[0][1].get("evaluations", []) == []

    # A set of the caller's own, and another workspace's task put into it.
    own = a_connection(db, held.other.id, "Own")
    created = client.post(f"{base}/task-sets", json={"connection_id": str(own.id), "name": "Mine", "note": ""})
    assert created.status_code == 201, created.text
    address = f"{base}/task-sets/{created.json()['id']}/tasks"
    taken = [answered(client, "PUT", address, {"task_ids": [str(t)]}) for t in (held.ids["task_id"], uuid.uuid4())]
    assert taken[0] == taken[1] and taken[0][0] >= 400


def test_a_viewer_changes_nothing_and_an_editor_nothing_that_is_an_owners(
    client: TestClient, sign_in: Callable, db: Db, held: SimpleNamespace, reader: StandInReader
) -> None:
    """Every route that changes something answers a viewer 403; every owner's route answers an editor 403; and
    a viewer and an editor are refused the owner's reads. No request here changes anything."""
    # Reads are let through to where the reader would be asked: it is not there, which is an answer of its own.
    away = unavailable()
    reader.answers = dict.fromkeys(
        ("tables", "table", "joins", "search", "values", "state", "package", "check", "archive", "export"), away
    )
    reader.ask = lambda *_asked, **_more: (_ for _ in ()).throw(away)  # type: ignore[method-assign]
    entries, wrong = db.query(AuditEntry).count(), []
    for person, refused in (("viewer@example.com", OWNERS | EDITORS), ("editor@example.com", OWNERS)):
        sign_in(person)
        for method, name, path, body in routes(client):
            if method != "GET" and name not in refused:
                # An editor's own to do: doing it here would change what the rest of the walk meets.
                continue
            status, said = answered(client, method, filled(path, held.ids), body)
            if name in refused or name in OWNER_READS:
                if status != 403:
                    wrong.append(f"{person} {name}: {status} {said}")
            elif method == "GET":
                assert status not in (401, 403), f"{person} {name}"
        client.post("/api/auth/sign-out")
    assert wrong == [], "\n".join(wrong)
    # A viewer may download, and every download is recorded. Nothing else was.
    added = db.scalars(
        select(AuditEntry.action).order_by(AuditEntry.at.desc()).limit(db.query(AuditEntry).count() - entries)
    )
    assert all(action.endswith("downloaded") or action.endswith("exported") for action in added)
