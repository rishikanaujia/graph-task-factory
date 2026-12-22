"""Reading a graph through the API: who may, which build is read, and what happens when it cannot be."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, scopes
from graph_task_factory.dal.models import Connection
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.graphs import HttpReader, NoReader, make_reader, unavailable
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import StandInReader
from graph_task_factory.utils.graph_view import TableList

NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
TABLE = {"name": "orders", "is_view": False, "columns": 7, "rows": 20000, "indexed_columns": 2, "values": 9, "joins": 3}
JOIN = {
    "from_table": "orders",
    "from_column": "customer_id",
    "to_table": "customers",
    "to_column": "customer_id",
    "origin": "inferred",
    "status": "proposed",
    "evidence": "name",
    "measured": "source",
    "shared": 940,
    "overlap_from": 1.0,
    "overlap_to": 0.94,
    "unique_from": False,
    "unique_to": True,
    "cardinality": "many_to_one",
    "confidence": 1.0,
    "partial": False,
    "blocked": None,
    "usable": True,
}
COLUMN = {
    "name": "status",
    "native_type": "text",
    "data_type": "text",
    "nullable": True,
    "in_primary_key": False,
    "role": "category",
    "role_reason": "few distinct values",
    "rows_read": 20000,
    "non_null": 20000,
    "distinct": 4,
    "max_length": 9,
    "avg_length": 6.5,
    "sampled": False,
    "indexed": True,
    "not_indexed_reason": "",
    "values_truncated": False,
    "values": 4,
    "personal_data": "",
    "excluded": False,
    "included": "",
}
ANSWERS = {
    "tables": {"snapshot": "s-9044ad1", "built_at": None, "tables": [TABLE]},
    "table": {"name": "orders", "is_view": False, "rows": 20000, "columns": [COLUMN], "joins": [JOIN], "notes": []},
    "values": {
        "table": "orders",
        "column": "status",
        "total": 4,
        "offset": 0,
        "values": [{"value": "shipped", "rows": 12000}],
    },
    "joins": {"joins": [JOIN]},
    "search": {
        "query": "shipped",
        "exact": [{"table": "orders", "column": "status", "stored": "shipped", "rows": 12000, "role": "category"}],
        "similar": [],
    },
}
ROUTES = [
    ("tables", {}),
    ("table", {"name": "orders"}),
    ("values", {"table": "orders", "column": "status"}),
    ("joins", {}),
    ("search", {"q": "shipped"}),
]


def now() -> datetime:
    return datetime.now(UTC)


@pytest.fixture
def connection(db: Db, team: dict, person: Callable) -> Connection:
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


@pytest.fixture
def graph(db: Db, connection: Connection, reader: StandInReader) -> uuid.UUID:
    """A graph built from two tables, which are also the connection's scope. Returns the build's id."""
    scopes.keep_catalogue(
        db, connection.id, now(), [{"name": n, "is_view": False, "columns": 3} for n in ("customers", "orders")]
    )
    scopes.set_scope(db, connection.id, ["orders", "customers"], None, now())
    build = builds.claim(
        db, builds.start(db, connection.id, ["orders", "customers"], None, now(), builds.BuildPatience()).id, now()
    )
    builds.finish(db, build, now(), "succeeded", snapshot="s-9044ad1", report={})
    db.commit()
    reader.answers = dict(ANSWERS)
    return build.id


@pytest.mark.parametrize(("question", "params"), ROUTES)
def test_a_member_reads_the_graph_of_the_latest_build_that_succeeded(
    client: TestClient,
    db: Db,
    base: str,
    connection: Connection,
    graph: uuid.UUID,
    reader: StandInReader,
    sign_in: Callable[[str], None],
    question: str,
    params: dict,
) -> None:
    """A viewer may read. The reader is asked for this connection and its current build, and the answer says which."""
    sign_in("viewer@example.com")
    answer = client.get(f"{base}/{question}", params=params)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["build"] == {
        "id": str(graph),
        "built_at": body["build"]["built_at"],
        "snapshot": "s-9044ad1",
        "scope_tables": 2,
        "is_of_scope": True,
        "decisions_waiting": 0,
    }
    assert body["build"]["built_at"]
    # The page of values is asked for with the limits the route applies when none is given.
    sent = params | ({"offset": 0, "limit": 100} if question == "values" else {})
    assert reader.asked == [(str(connection.id), str(graph), question, sent)]
    kept = {k: v for k, v in body.items() if k != "build"}
    # With no decision made, a join and a column are as the graph has them, and nothing is waiting.
    undecided = {"decision": None, "waiting": False}
    table = ANSWERS["table"] | {"columns": [COLUMN | undecided], "joins": [JOIN | undecided], "describes": []}
    expected = {
        "tables": {"tables": [TABLE]},
        "table": {"table": table},
        "values": {"page": ANSWERS["values"]},
        "joins": {"joins": [JOIN | undecided]},
        "search": {"result": ANSWERS["search"]},
    }[question]
    assert kept == expected


@pytest.mark.parametrize(("question", "params"), ROUTES)
def test_no_graph_route_answers_without_a_session_or_to_someone_outside_the_workspace(
    client: TestClient,
    base: str,
    graph: uuid.UUID,
    reader: StandInReader,
    team: dict,
    sign_in: Callable[[str], None],
    question: str,
    params: dict,
) -> None:
    """Signed out: 401. Not a member, or the connection named under another workspace: "not found". Nothing is asked."""
    assert client.get(f"{base}/{question}", params=params).status_code == 401
    sign_in("outsider@example.com")
    refused = client.get(f"{base}/{question}", params=params)
    assert (refused.status_code, refused.json()) == (404, NOT_FOUND)
    under_theirs = base.replace(str(team["workspace"].id), str(team["other"].id))
    assert client.get(f"{under_theirs}/{question}", params=params).json() == NOT_FOUND
    assert client.get(f"{base.rsplit('/', 2)[0]}/not-an-id/graph/{question}", params=params).status_code == 404
    assert reader.asked == []


def test_before_a_graph_is_built_the_answer_says_so_and_the_reader_is_not_asked(
    client: TestClient, db: Db, base: str, connection: Connection, reader: StandInReader, sign_in: Callable[[str], None]
) -> None:
    """No build, a build still running, and a build that failed: none is a graph."""
    sign_in("viewer@example.com")
    assert client.get(f"{base}/tables").json()["error"]["code"] == "no_graph"
    running = builds.claim(
        db, builds.start(db, connection.id, ["orders"], None, now(), builds.BuildPatience()).id, now()
    )
    db.commit()
    assert client.get(f"{base}/tables").status_code == 409
    builds.finish(db, running, now(), "failed", outcome="no_answer", detail="No answer.")
    db.commit()
    answer = client.get(f"{base}/joins")
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "no_graph")
    assert reader.asked == []


def test_a_later_build_that_fails_leaves_the_graph_being_read_and_a_new_one_replaces_it(
    client: TestClient,
    db: Db,
    base: str,
    connection: Connection,
    graph: uuid.UUID,
    reader: StandInReader,
    sign_in: Callable[[str], None],
) -> None:
    """The graph is the last build that succeeded: a failed build after it changes nothing, a successful one does."""
    sign_in("editor@example.com")
    patience = builds.BuildPatience()
    failed = builds.claim(db, builds.start(db, connection.id, ["orders"], None, now(), patience).id, now())
    builds.finish(db, failed, now(), "failed", outcome="no_answer", detail="No answer.")
    db.commit()
    assert client.get(f"{base}/tables").json()["build"]["id"] == str(graph)

    newer = builds.claim(db, builds.start(db, connection.id, ["orders"], None, now(), patience).id, now())
    builds.finish(db, newer, now(), "succeeded", snapshot="s-new", report={})
    db.commit()
    build = client.get(f"{base}/tables").json()["build"]
    assert (build["id"], build["snapshot"], build["scope_tables"]) == (str(newer.id), "s-new", 1)
    assert build["is_of_scope"] is False, "it was built from one table and the scope names two"
    assert [asked[1] for asked in reader.asked] == [str(graph), str(newer.id)]


def test_names_and_limits_are_checked_before_the_reader_is_asked_and_its_refusals_are_passed_on(
    client: TestClient, base: str, graph: uuid.UUID, reader: StandInReader, sign_in: Callable[[str], None]
) -> None:
    """A missing or oversized name is refused here. A name that is not in the graph is the reader's to refuse."""
    sign_in("viewer@example.com")
    for path, params in (
        ("table", {}),
        ("table", {"name": ""}),
        ("table", {"name": "x" * 513}),
        ("values", {"table": "orders"}),
        ("values", {"table": "orders", "column": "status", "limit": 501}),
        ("values", {"table": "orders", "column": "status", "offset": -1}),
        ("search", {}),
        ("search", {"q": "x" * 201}),
    ):
        assert client.get(f"{base}/{path}", params=params).json()["error"]["code"] == "invalid_request"
    assert reader.asked == []

    # Names are a customer's and may hold anything; they go to the reader as they are.
    odd = 'Order "Lines"/2024; DROP'
    reader.answers["table"] = ApiError(404, "not_in_graph", "That table is not in this graph.")
    answer = client.get(f"{base}/table", params={"name": odd})
    assert (answer.status_code, answer.json()["error"]) == (
        404,
        {"code": "not_in_graph", "message": "That table is not in this graph."},
    )
    assert reader.asked[-1][3] == {"name": odd}


def test_when_the_graph_cannot_be_read_the_answer_says_so_and_nothing_else_breaks(
    client: TestClient, base: str, graph: uuid.UUID, reader: StandInReader, sign_in: Callable[[str], None]
) -> None:
    """The reader is down, or the store is gone: a sentence a person can act on, and the connection still reads."""
    sign_in("viewer@example.com")
    reader.answers["tables"] = unavailable()
    answer = client.get(f"{base}/tables")
    assert (answer.status_code, answer.json()["error"]["code"]) == (503, "graph_unavailable")
    assert "Try again in a moment" in answer.json()["error"]["message"]
    reader.answers["tables"] = ApiError(
        409, "graph_unreadable", "This connection's graph cannot be read. Build it again."
    )
    assert client.get(f"{base}/tables").json()["error"]["code"] == "graph_unreadable"
    assert client.get(base.rsplit("/", 1)[0]).status_code == 200, "the connection's own page is unaffected"


def served(handler: Callable[[httpx.Request], httpx.Response]) -> HttpReader:
    return HttpReader(httpx.Client(base_url="http://reader:8100", transport=httpx.MockTransport(handler)), "the-token")


def test_the_reader_is_asked_by_id_with_the_token_and_its_answer_is_checked() -> None:
    """The address is made of the two ids; the token goes in a header; an empty parameter is left out."""
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ANSWERS["tables"])

    connection, build = uuid.uuid4(), uuid.uuid4()
    found = served(answer).ask(connection, build, "tables", TableList, table=None, q="a b/c")
    assert found.tables[0].name == "orders"
    (request,) = seen
    assert request.url.path == f"/v1/stores/{connection}/{build}/tables"
    assert dict(request.url.params) == {"q": "a b/c"}
    assert request.headers["authorization"] == "Bearer the-token"


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (
            404,
            {"error": {"code": "not_in_graph", "message": "That column is not in this graph."}},
            (404, "not_in_graph"),
        ),
        (
            404,
            {"error": {"code": "no_store", "message": "There is no graph for that build."}},
            (409, "graph_unreadable"),
        ),
        (409, {"error": {"code": "store_unreadable", "message": "x"}}, (409, "graph_unreadable")),
        # This installation's set-up, which the person asking cannot mend: said as "cannot be read just now".
        (
            401,
            {"error": {"code": "not_allowed", "message": "The reader does not know who is asking."}},
            (503, "graph_unavailable"),
        ),
        (
            500,
            {"error": {"code": "internal_error", "message": "The reader failed to answer."}},
            (503, "graph_unavailable"),
        ),
        (502, "<html>bad gateway</html>", (503, "graph_unavailable")),
        # A success that is not in the agreed shape is not passed on half-understood.
        (200, {"tables": "not a list"}, (503, "graph_unavailable")),
        (200, "not json", (503, "graph_unavailable")),
    ],
)
def test_what_the_reader_refuses_or_gets_wrong_becomes_an_answer_a_person_can_use(
    status: int, body: object, expected: tuple[int, str], caplog: pytest.LogCaptureFixture
) -> None:
    """Each kind of answer that is not a usable success maps to one of three things the page can say."""

    def answer(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body) if isinstance(body, dict) else httpx.Response(status, text=body)

    with pytest.raises(ApiError) as raised:
        served(answer).ask(uuid.uuid4(), uuid.uuid4(), "tables", TableList)
    assert (raised.value.status, raised.value.code) == expected
    assert "the-token" not in caplog.text


def test_a_reader_that_is_not_there_or_not_configured_is_said_plainly(caplog: pytest.LogCaptureFixture) -> None:
    """Nothing listening, and no address at all: "cannot be read just now", and the log has no token."""

    def refuse(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    for reader in (served(refuse), NoReader(), make_reader("", "")):
        with pytest.raises(ApiError) as raised:
            reader.ask(uuid.uuid4(), uuid.uuid4(), "tables", TableList)
        assert (raised.value.status, raised.value.code) == (503, "graph_unavailable")
    assert isinstance(make_reader("http://reader:8100", "t"), HttpReader)
    assert "the-token" not in caplog.text


def test_the_readers_address_and_token_come_from_the_environment() -> None:
    """The address loses a trailing slash, and the token stays out of the settings' text."""
    read = Settings.from_env({"GTF_READER_URL": "http://reader:8100/", "GTF_READER_TOKEN": " the-reader-token "})
    assert (read.reader_url, read.reader_token) == ("http://reader:8100", "the-reader-token")
    assert "the-reader-token" not in repr(read)
    assert Settings.from_env({}).reader_url == ""
