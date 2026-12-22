"""Deciding about a graph through the API: who may, what is recorded, and how a decision shows before it is built in."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, decisions, scopes
from graph_task_factory.dal.models import (
    AuditEntry,
    ColumnDecision,
    Connection,
    DescriptionDecision,
    GraphNote,
    JoinDecision,
)
from graph_task_factory.dal.models import GraphBuild as GraphBuildRecord
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.tests.conftest import StandInReader
from graph_task_factory.server.tests.test_graph import ANSWERS, COLUMN, JOIN
from graph_task_factory.utils.graph_view import DescribesView

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
CUSTOMER = {"from_table": "orders", "from_column": "customer_id", "to_table": "customers", "to_column": "customer_id"}
STATUS = {"table": "orders", "column": "status"}
CUSTOMERS = ANSWERS["table"] | {
    "name": "customers",
    "columns": [COLUMN | {"name": "customer_id"}, COLUMN | {"name": "email"}],
}
ORDERS = ANSWERS["table"] | {"columns": [COLUMN, COLUMN | {"name": "customer_id"}]}


def now() -> datetime:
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
        created_at=now(),
        changed_at=now(),
    )
    db.add(made)
    db.commit()
    return made


@pytest.fixture
def base(connection: Connection) -> str:
    return f"/api/workspaces/{connection.workspace_id}/connections/{connection.id}/graph"


def build_graph(db: Db, connection: Connection) -> uuid.UUID:
    """A build that succeeds now, having applied the decisions as they stand, as the builder does."""
    patience = builds.BuildPatience()
    build = builds.claim(db, builds.start(db, connection.id, ["customers", "orders"], None, now(), patience).id, now())
    applied = decisions.snapshot(db, connection.id)
    builds.finish(db, build, now(), "succeeded", snapshot="s-1", report={}, decisions=applied)
    db.commit()
    return build.id


@pytest.fixture
def graph(db: Db, connection: Connection, reader: StandInReader, sign_in: Callable[[str], None]) -> uuid.UUID:
    """A graph of two tables, read by a stand-in reader, with the editor signed in."""
    scopes.keep_catalogue(
        db, connection.id, now(), [{"name": n, "is_view": False, "columns": 3} for n in ("customers", "orders")]
    )
    scopes.set_scope(db, connection.id, ["orders", "customers"], None, now())
    built = build_graph(db, connection)

    def table(_connection, _build, _question, shape, name):  # noqa: ANN001, ANN202
        if name not in ("orders", "customers"):
            raise ApiError(404, "not_in_graph", "That table is not in this graph.")
        return shape.model_validate(ORDERS if name == "orders" else CUSTOMERS)

    real = reader.ask

    def ask(connection_id, build_id, question, shape, **params):  # noqa: ANN001, ANN202, ANN003
        if question == "table":
            reader.asked.append((str(connection_id), str(build_id), question, params))
            return table(connection_id, build_id, question, shape, **params)
        return real(connection_id, build_id, question, shape, **params)

    reader.ask = ask  # type: ignore[method-assign]
    reader.answers = dict(ANSWERS)
    sign_in("editor@example.com")
    return built


def code(response) -> tuple[int, str]:  # noqa: ANN001
    return response.status_code, response.json()["error"]["code"]


def test_a_rejected_join_reads_as_rejected_at_once_and_waits_for_a_build(
    client: TestClient, db: Db, base: str, connection: Connection, graph: uuid.UUID
) -> None:
    """Recorded with who and when, shown on the join straight away, and counted as waiting until the next build."""
    answer = client.put(f"{base}/joins/decision", json=CUSTOMER | {"decision": "rejected"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["joins"] == [
        {
            "a_table": "customers",
            "a_column": "customer_id",
            "b_table": "orders",
            "b_column": "customer_id",
            "decision": "rejected",
            "waiting": True,
        }
    ]
    assert answer.json()["waiting"] == 1
    stored = db.scalars(select(JoinDecision)).one()
    assert (stored.decision, stored.a_table, stored.b_table) == ("rejected", "customers", "orders")

    shown = client.get(f"{base}/joins").json()
    (join,) = shown["joins"]
    assert (join["status"], join["decision"], join["waiting"]) == ("rejected", "rejected", True)
    assert join["usable"] is True, "the graph still uses it until it is built again; the page says both"
    assert shown["build"]["decisions_waiting"] == 1
    on_table = client.get(f"{base}/table", params={"name": "orders"}).json()["table"]["joins"][0]
    assert (on_table["status"], on_table["waiting"]) == ("rejected", True)
    connection_url = base.rsplit("/", 1)[0]
    assert client.get(connection_url).json()["decisions_waiting"] == 1

    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "graph.join_decided")).one()
    assert entry.actor == "editor@example.com" and entry.workspace_id == connection.workspace_id
    assert entry.details["between"] == ["customers.customer_id", "orders.customer_id"]
    assert entry.details["decision"] == "rejected"

    # Built again: the decision is in the graph, and nothing waits.
    build_graph(db, connection)
    after = client.get(f"{base}/joins").json()
    assert (after["joins"][0]["decision"], after["joins"][0]["waiting"], after["build"]["decisions_waiting"]) == (
        "rejected",
        False,
        0,
    )
    assert client.get(connection_url).json()["decisions_waiting"] == 0


def test_a_decision_is_about_a_pair_of_columns_whichever_way_round_it_is_said(
    client: TestClient, db: Db, base: str, graph: uuid.UUID
) -> None:
    """Confirmed one way round, then rejected the other: one decision, the later one."""
    client.put(f"{base}/joins/decision", json=CUSTOMER | {"decision": "confirmed"})
    reversed_pair = {
        "from_table": "customers",
        "from_column": "customer_id",
        "to_table": "orders",
        "to_column": "customer_id",
        "decision": "rejected",
    }
    assert client.put(f"{base}/joins/decision", json=reversed_pair).status_code == 200
    assert [d.decision for d in db.scalars(select(JoinDecision))] == ["rejected"]


def test_withdrawing_a_decision_that_was_built_in_shows_at_once_and_also_waits(
    client: TestClient, db: Db, base: str, connection: Connection, graph: uuid.UUID, reader: StandInReader
) -> None:
    """The graph still carries the rejection; the page shows the join as undecided, and counts one thing waiting."""
    client.put(f"{base}/joins/decision", json=CUSTOMER | {"decision": "rejected"})
    build_graph(db, connection)
    reader.answers["joins"] = {"joins": [JOIN | {"status": "rejected", "usable": False}]}

    withdrawn = client.put(f"{base}/joins/decision", json=CUSTOMER | {"decision": None})
    assert (withdrawn.json()["joins"], withdrawn.json()["waiting"]) == ([], 1)
    join = client.get(f"{base}/joins").json()["joins"][0]
    assert (join["status"], join["decision"], join["waiting"], join["usable"]) == ("proposed", None, True, False)
    assert db.scalars(select(JoinDecision)).all() == []
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "graph.join_decided")).all()[-1]
    assert entry.details["decision"] == "withdrawn"


def test_a_join_a_person_adds_is_shown_without_figures_until_a_build_measures_it(
    client: TestClient, base: str, graph: uuid.UUID
) -> None:
    """Nothing in the graph proposes it: it is listed as a person's, confirmed, with no overlap and not usable yet."""
    added = {"from_table": "orders", "from_column": "status", "to_table": "customers", "to_column": "email"}
    answer = client.post(f"{base}/joins", json=added)
    assert answer.status_code == 200, answer.text
    assert answer.json()["joins"][0]["decision"] == "added"

    joins = client.get(f"{base}/joins").json()["joins"]
    assert len(joins) == 2
    new = joins[1]
    assert (new["from_table"], new["from_column"], new["to_table"], new["to_column"]) == (
        "customers",
        "email",
        "orders",
        "status",
    )
    assert (new["origin"], new["status"], new["evidence"], new["decision"], new["waiting"]) == (
        "recorded",
        "confirmed",
        "person",
        "added",
        True,
    )
    assert (new["overlap_from"], new["confidence"], new["measured"], new["usable"]) == (None, None, None, False)
    # On a table's own page it is listed where it touches that table.
    assert len(client.get(f"{base}/joins", params={"table": "orders"}).json()["joins"]) == 2
    assert code(client.put(f"{base}/joins/decision", json=added | {"decision": "added"})) == (422, "invalid_decision")
    # Taken back the same way as any other decision.
    assert client.put(f"{base}/joins/decision", json=added | {"decision": None}).json()["joins"] == []
    assert len(client.get(f"{base}/joins").json()["joins"]) == 1


def test_a_column_is_excluded_included_or_marked_and_the_decision_shows_on_the_table(
    client: TestClient, db: Db, base: str, connection: Connection, graph: uuid.UUID
) -> None:
    """One decision for a column, the latest; shown beside what the graph still holds of it."""
    for decision in ("excluded", "included", "marked"):
        answer = client.put(f"{base}/columns/decision", json=STATUS | {"decision": decision})
        assert answer.status_code == 200, answer.text
        assert answer.json()["columns"] == [
            {"table": "orders", "column": "status", "decision": decision, "waiting": True}
        ]
    assert [d.decision for d in db.scalars(select(ColumnDecision))] == ["marked"]

    columns = {c["name"]: c for c in client.get(f"{base}/table", params={"name": "orders"}).json()["table"]["columns"]}
    assert (columns["status"]["decision"], columns["status"]["waiting"]) == ("marked", True)
    assert columns["status"]["indexed"] is True, "its values are in the graph until it is built again"
    assert (columns["customer_id"]["decision"], columns["customer_id"]["waiting"]) == (None, False)
    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "graph.column_decided")).all()
    assert [e.details["decision"] for e in entries] == ["excluded", "included", "marked"]
    assert entries[0].details["column"] == "orders.status"

    build_graph(db, connection)
    built_in = client.get(f"{base}/table", params={"name": "orders"}).json()["table"]["columns"][0]
    assert (built_in["decision"], built_in["waiting"]) == ("marked", False)
    assert client.put(f"{base}/columns/decision", json=STATUS | {"decision": None}).json()["columns"] == []


def test_a_note_is_set_changed_and_cleared_and_the_audit_log_does_not_repeat_it(
    client: TestClient, db: Db, base: str, graph: uuid.UUID
) -> None:
    """One note for a table and one for each column, with who wrote it; an empty text removes it."""
    text = "One row for each order line. Status 'X' means cancelled."
    assert client.put(f"{base}/notes", json={"table": "orders", "text": f"  {text}  "}).status_code == 200
    client.put(f"{base}/notes", json={"table": "orders", "column": "status", "text": "Four values."})
    client.put(f"{base}/notes", json={"table": "orders", "column": "status", "text": "Five values, since March."})
    notes = client.get(f"{base}/table", params={"name": "orders"}).json()["table"]["notes"]
    assert notes == [
        {"table": "orders", "column": "", "text": text, "author": "editor@example.com", "waiting": True},
        {
            "table": "orders",
            "column": "status",
            "text": "Five values, since March.",
            "author": "editor@example.com",
            "waiting": True,
        },
    ]
    assert client.get(f"{base}/table", params={"name": "customers"}).json()["table"]["notes"] == []
    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "graph.note_set")).all()
    assert entries[0].details["on"] == "orders" and entries[0].details["characters"] == len(text)
    assert "cancelled" not in str([e.details for e in entries])

    cleared = client.put(f"{base}/notes", json={"table": "orders", "column": "status", "text": "   "})
    assert [n["column"] for n in cleared.json()["notes"]] == [""]
    assert len(db.scalars(select(GraphNote)).all()) == 1


@pytest.mark.parametrize(
    ("path", "method", "body", "expected"),
    [
        ("joins/decision", "put", CUSTOMER | {"to_table": "payroll", "decision": "rejected"}, (404, "not_in_graph")),
        ("joins/decision", "put", CUSTOMER | {"to_column": "nothing", "decision": "confirmed"}, (404, "not_in_graph")),
        ("joins/decision", "put", CUSTOMER | {"decision": "maybe"}, (422, "invalid_decision")),
        (
            "joins/decision",
            "put",
            {
                "from_table": "orders",
                "from_column": "status",
                "to_table": "orders",
                "to_column": "status",
                "decision": "confirmed",
            },
            (422, "invalid_decision"),
        ),
        ("joins", "post", CUSTOMER | {"from_column": "nothing"}, (404, "not_in_graph")),
        (
            "columns/decision",
            "put",
            {"table": "orders", "column": "nothing", "decision": "excluded"},
            (404, "not_in_graph"),
        ),
        ("columns/decision", "put", STATUS | {"decision": "hidden"}, (422, "invalid_decision")),
        ("notes", "put", {"table": "payroll", "text": "A note."}, (404, "not_in_graph")),
        ("notes", "put", {"table": "orders", "column": "nothing", "text": "A note."}, (404, "not_in_graph")),
        ("notes", "put", {"table": "orders", "text": "x" * 2001}, (422, "invalid_request")),
        ("joins/decision", "put", CUSTOMER | {"decision": "rejected", "extra": 1}, (422, "invalid_request")),
    ],
)
def test_a_decision_about_something_that_is_not_in_the_graph_is_refused_and_nothing_is_recorded(
    client: TestClient, db: Db, base: str, graph: uuid.UUID, path: str, method: str, body: dict, expected: tuple
) -> None:
    """A table or a column that is not there, a decision that is not one, a join of a column with itself."""
    assert code(getattr(client, method)(f"{base}/{path}", json=body)) == expected
    assert client.get(f"{base}/decisions").json() == {
        "joins": [],
        "columns": [],
        "descriptions": [],
        "notes": [],
        "waiting": 0,
        "not_applied": [],
    }
    assert db.scalars(select(AuditEntry).where(AuditEntry.action.like("graph.%"))).all() == []


def test_a_decision_about_something_since_dropped_can_still_be_seen_and_taken_back(
    client: TestClient, db: Db, base: str, connection: Connection, graph: uuid.UUID, reader: StandInReader
) -> None:
    """The column left the database after the decision. It is listed, with what the build said, and can be withdrawn."""
    decisions.decide_column(db, connection.id, ("orders", "legacy_code"), "excluded", None, now())
    patience = builds.BuildPatience()
    build = builds.claim(db, builds.start(db, connection.id, ["orders"], None, now(), patience).id, now())
    report = {"decisions_not_applied": ["an exclusion of orders.legacy_code"]}
    builds.finish(
        db, build, now(), "succeeded", snapshot="s-2", report=report, decisions=decisions.snapshot(db, connection.id)
    )
    db.commit()

    listed = client.get(f"{base}/decisions").json()
    assert listed["columns"] == [{"table": "orders", "column": "legacy_code", "decision": "excluded", "waiting": False}]
    assert listed["not_applied"] == ["an exclusion of orders.legacy_code"]
    # Withdrawing asks the reader nothing: the column is not there to be checked.
    asked = len(reader.asked)
    gone = client.put(f"{base}/columns/decision", json={"table": "orders", "column": "legacy_code", "decision": None})
    assert (gone.status_code, gone.json()["columns"], len(reader.asked)) == (200, [], asked)


def test_before_a_graph_is_built_decisions_cannot_be_made_and_can_be_listed(
    client: TestClient, base: str, connection: Connection, reader: StandInReader, sign_in: Callable[[str], None]
) -> None:
    """With no graph there is nothing to decide about, and nothing to check a name against."""
    sign_in("editor@example.com")
    assert code(client.put(f"{base}/joins/decision", json=CUSTOMER | {"decision": "rejected"})) == (409, "no_graph")
    assert code(client.put(f"{base}/columns/decision", json=STATUS | {"decision": "excluded"})) == (409, "no_graph")
    assert code(client.put(f"{base}/notes", json={"table": "orders", "text": "A note."})) == (409, "no_graph")
    assert client.get(f"{base}/decisions").json()["waiting"] == 0
    assert reader.asked == []


DECIDING = [
    ("put", "joins/decision", CUSTOMER | {"decision": "rejected"}),
    ("post", "joins", CUSTOMER),
    ("put", "columns/decision", STATUS | {"decision": "excluded"}),
    ("put", "notes", {"table": "orders", "text": "A note."}),
]


@pytest.mark.parametrize(("method", "path", "body"), DECIDING)
def test_only_editors_and_owners_decide(
    client: TestClient,
    db: Db,
    base: str,
    graph: uuid.UUID,
    team: dict,
    sign_in: Callable[[str], None],
    method: str,
    path: str,
    body: dict,
) -> None:
    """A viewer is told so; someone outside the workspace is told "not found"; signed out, 401. Nothing is recorded."""
    sign_in("viewer@example.com")
    assert code(getattr(client, method)(f"{base}/{path}", json=body)) == (403, "not_allowed")
    assert client.get(f"{base}/decisions").status_code == 200, "a viewer reads what was decided"
    sign_in("outsider@example.com")
    refused = getattr(client, method)(f"{base}/{path}", json=body)
    assert (refused.status_code, refused.json()) == (404, NOT_FOUND)
    assert client.get(f"{base}/decisions").json() == NOT_FOUND
    client.post("/api/auth/sign-out")
    assert getattr(client, method)(f"{base}/{path}", json=body).status_code == 401
    assert db.scalars(select(JoinDecision)).all() == [] and db.scalars(select(ColumnDecision)).all() == []
    sign_in("owner@example.com")
    assert getattr(client, method)(f"{base}/{path}", json=body).status_code == 200


def test_deleting_a_connection_removes_what_was_decided_about_its_graph(
    client: TestClient, db: Db, base: str, graph: uuid.UUID
) -> None:
    """Decisions and notes name a customer's tables and columns; they do not outlive the connection."""
    client.put(f"{base}/joins/decision", json=CUSTOMER | {"decision": "rejected"})
    client.put(f"{base}/columns/decision", json=STATUS | {"decision": "excluded"})
    client.put(f"{base}/notes", json={"table": "orders", "text": "A note."})
    assert client.delete(base.rsplit("/", 1)[0]).status_code == 204
    for model in (JoinDecision, ColumnDecision, GraphNote):
        assert db.scalars(select(model)).all() == []


MEANINGS = [{"code": "D", "meaning": "Delivered"}, {"code": "O", "meaning": "Open"}]
STATUS_NAME = {"code": "status", "description": "status_name", "status": "linked", "codes": 2, "meanings": MEANINGS}
REJECT_STATUS = {"table": "orders", "code": "status", "description": "status_name"}


@pytest.fixture
def described(graph: uuid.UUID, reader: StandInReader) -> uuid.UUID:
    """The orders table links its status codes to their names."""
    asked = reader.ask

    def ask(connection_id, build_id, question, shape, **params):  # noqa: ANN001, ANN202, ANN003
        found = asked(connection_id, build_id, question, shape, **params)
        if question == "table" and params.get("name") == "orders":
            return found.model_copy(update={"describes": [DescribesView.model_validate(STATUS_NAME)]})
        return found

    reader.ask = ask  # type: ignore[method-assign]
    return graph


def test_a_code_s_description_is_rejected_at_once_waits_for_a_build_and_can_be_withdrawn(
    client: TestClient, db: Db, base: str, connection: Connection, described: uuid.UUID
) -> None:
    """Shown on the table with its meanings, rejected with who and when and an audit entry naming the two columns,
    counted as waiting until the next build hands it over, and withdrawn the same way (docs/product/R17.md)."""
    shown = client.get(f"{base}/table", params={"name": "orders"}).json()["table"]["describes"]
    assert shown == [STATUS_NAME | {"decision": None, "waiting": False, "meanings_hidden": False}]

    answer = client.put(f"{base}/descriptions/decision", json=REJECT_STATUS | {"decision": "rejected"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["descriptions"] == [REJECT_STATUS | {"decision": "rejected", "waiting": True}]
    assert answer.json()["waiting"] == 1
    stored = db.scalars(select(DescriptionDecision)).one()
    assert (stored.table_name, stored.code_column, stored.description_column, stored.decision) == (
        "orders",
        "status",
        "status_name",
        "rejected",
    )
    (pair,) = client.get(f"{base}/table", params={"name": "orders"}).json()["table"]["describes"]
    assert (pair["status"], pair["decision"], pair["waiting"]) == ("linked", "rejected", True)
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "graph.description_decided")).one()
    assert entry.details == {
        "id": str(connection.id),
        "code": "orders.status",
        "description": "orders.status_name",
        "decision": "rejected",
    }

    # The next build is handed it, and nothing waits.
    build_graph(db, connection)
    assert db.scalars(select(GraphBuildRecord)).all()[-1].decisions["descriptions"] == [
        ["orders", "status", "status_name", "rejected"]
    ]
    assert client.get(f"{base}/decisions").json()["waiting"] == 0

    withdrawn = client.put(f"{base}/descriptions/decision", json=REJECT_STATUS | {"decision": None})
    assert withdrawn.json()["descriptions"] == [] and withdrawn.json()["waiting"] == 1
    assert db.scalars(select(DescriptionDecision)).all() == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (REJECT_STATUS | {"description": "status", "decision": "rejected"}, (404, "not_in_graph")),
        (REJECT_STATUS | {"table": "customers", "decision": "rejected"}, (404, "not_in_graph")),
        (REJECT_STATUS | {"table": "nowhere", "decision": "rejected"}, (404, "not_in_graph")),
        (REJECT_STATUS | {"decision": "confirmed"}, (422, "invalid_decision")),
    ],
)
def test_only_a_pair_the_graph_links_can_be_rejected_and_nothing_is_recorded_otherwise(
    client: TestClient, db: Db, base: str, described: uuid.UUID, body: dict, expected: tuple
) -> None:
    """Two columns the graph does not link, a table without that pair or not in the graph, or a decision that is
    not one. A linked pair is already used, so there is nothing to confirm."""
    assert code(client.put(f"{base}/descriptions/decision", json=body)) == expected
    assert db.scalars(select(DescriptionDecision)).all() == []
    assert db.scalars(select(AuditEntry).where(AuditEntry.action.like("graph.%"))).all() == []


def test_a_pair_s_meanings_are_not_shown_once_either_column_is_off_limits(
    client: TestClient, base: str, described: uuid.UUID
) -> None:
    """As a column's values are not: from when the decision is made, not from the next build."""
    assert client.put(f"{base}/columns/decision", json=STATUS | {"decision": "marked"}).status_code == 200
    (pair,) = client.get(f"{base}/table", params={"name": "orders"}).json()["table"]["describes"]
    assert (pair["meanings"], pair["meanings_hidden"], pair["codes"]) == ([], True, 2)


def test_viewers_cannot_reject_a_description(
    client: TestClient, db: Db, base: str, described: uuid.UUID, sign_in: Callable[[str], None]
) -> None:
    """Deciding is for editors and owners; a viewer is refused and nothing is recorded."""
    sign_in("viewer@example.com")
    assert code(client.put(f"{base}/descriptions/decision", json=REJECT_STATUS | {"decision": "rejected"}))[0] == 403
    assert db.scalars(select(DescriptionDecision)).all() == []
