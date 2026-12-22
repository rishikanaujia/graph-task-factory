"""The reader: what it answers about a graph, whom it answers, and how many stores it keeps open."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import BuildOptions, build_graph
from graph_task_factory.engine.graph.decisions import Decisions, Note, pair
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.workers import stores
from graph_task_factory.workers.reader import ReaderSettings, SettingsError, create_app

TOKEN = "the-reader-token-for-tests"
CONNECTION = uuid.UUID("11111111-1111-1111-1111-111111111111")
DEPT = pair(("courses", "dept_code"), ("departments", "dept_code"))


def build_store(
    data_dir: Path, settings: ConnectionSettings, connection_id: uuid.UUID = CONNECTION, **options: object
) -> uuid.UUID:
    """Build a graph where the builder would put it. Returns the build's id."""
    build_id = uuid.uuid4()
    with connect(settings) as connector:
        build_graph(
            connector, stores.store_path(data_dir, connection_id, build_id), str(connection_id), BuildOptions(**options)
        )  # type: ignore[arg-type]
    return build_id


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def client(data_dir: Path) -> Iterator[TestClient]:
    app = create_app(ReaderSettings(data_dir, TOKEN, open_stores=2))
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as test_client:
        test_client.app = app  # type: ignore[attr-defined]
        yield test_client
    app.state.stores.close()


@pytest.fixture
def built(data_dir: Path, school_settings: ConnectionSettings) -> str:
    """The school database's graph, with a rejected join, an excluded column and a note. Returns its address."""
    decided = Decisions(
        rejected_joins=frozenset({DEPT}),
        excluded_columns=frozenset({("offerings", "term")}),
        notes=(Note(table="courses", text="One row for each course.", author="ada@example.com"),),
    )
    return f"/v1/stores/{CONNECTION}/{build_store(data_dir, school_settings, decisions=decided)}"


def test_tables_are_listed_with_what_the_graph_holds_of_each(client: TestClient, built: str) -> None:
    """Every table by name, with its columns, rows, values indexed and the joins that touch it."""
    answer = client.get(f"{built}/tables")
    assert answer.status_code == 200
    body = answer.json()
    assert body["snapshot"].startswith("s-")
    tables = {t["name"]: t for t in body["tables"]}
    assert sorted(tables) == ["alumni", "child", "courses", "departments", "members", "offerings", "parent", "teams"]
    courses = tables["courses"]
    assert (courses["is_view"], courses["columns"], courses["rows"]) == (False, 4, 60)
    assert courses["indexed_columns"] >= 2 and courses["values"] >= 60 and courses["joins"] >= 2
    assert tables["parent"]["joins"] == 1, "the one key the database declares"


def test_a_table_shows_each_column_as_the_build_found_it(client: TestClient, built: str) -> None:
    """Role, profile, whether indexed and why not, a person's exclusion, its joins and its notes."""
    body = client.get(f"{built}/table", params={"name": "offerings"}).json()
    columns = {c["name"]: c for c in body["columns"]}
    assert list(columns) == ["offering_ref", "course_no", "offer_dept", "term"]
    term, dept = columns["term"], columns["offer_dept"]
    assert (term["excluded"], term["indexed"], term["not_indexed_reason"], term["values"]) == (
        True,
        False,
        "excluded by a person",
        0,
    )
    assert (dept["role"], dept["indexed"], dept["values"], dept["distinct"], dept["non_null"]) == (
        "category",
        True,
        8,
        8,
        200,
    )
    assert dept["native_type"] == "TEXT" and dept["personal_data"] == "" and dept["included"] == ""
    assert {(j["from_column"], j["to_table"]) for j in body["joins"]} >= {("course_no", "courses")}
    assert body["notes"] == [] and body["rows"] == 200

    courses = client.get(f"{built}/table", params={"name": "courses"}).json()
    assert courses["notes"] == [
        {"table": "courses", "column": "", "text": "One row for each course.", "author": "ada@example.com"}
    ]
    assert client.get(f"{built}/table", params={"name": "parent"}).json()["columns"][0]["in_primary_key"] is True


def test_joins_carry_their_evidence_a_persons_decision_and_whether_they_may_be_used(
    client: TestClient, built: str
) -> None:
    """Declared, found and rejected joins, each as recorded; `usable` is the engine's rule, not the reader's."""
    joins = client.get(f"{built}/joins").json()["joins"]

    def between(a: str, b: str) -> dict:
        return next(j for j in joins if {j["from_table"], j["to_table"]} == {a, b})

    declared = between("child", "parent")
    assert (declared["origin"], declared["status"], declared["confidence"], declared["usable"]) == (
        "declared",
        None,
        None,
        True,
    )
    rejected = between("courses", "departments")
    assert (rejected["origin"], rejected["status"], rejected["usable"]) == ("inferred", "rejected", False)
    assert rejected["confidence"] >= 0.8 and rejected["evidence"] == "name" and rejected["cardinality"] == "many_to_one"
    found = between("members", "teams")
    assert (found["evidence"], found["status"], found["usable"]) == ("key name", "proposed", True)
    assert found["overlap_from"] == 1.0 and found["unique_to"] is True and found["blocked"] is None

    only = client.get(f"{built}/joins", params={"table": "teams"}).json()["joins"]
    assert only and all("teams" in (j["from_table"], j["to_table"]) for j in only)


def test_a_columns_values_come_a_page_at_a_time_most_frequent_first(client: TestClient, built: str) -> None:
    """The stored spelling with the rows that hold it; a page is as long as asked, up to a limit."""
    where = {"table": "offerings", "column": "offer_dept"}
    first = client.get(f"{built}/values", params=where | {"limit": 3}).json()
    assert (first["total"], first["offset"], len(first["values"])) == (8, 0, 3)
    assert all(v["rows"] == 25 for v in first["values"]) and first["values"][0]["value"].isupper()
    rest = client.get(f"{built}/values", params=where | {"offset": 3, "limit": 500}).json()
    assert len(rest["values"]) == 5
    assert {v["value"] for v in first["values"]} | {v["value"] for v in rest["values"]} == {
        "MATH",
        "PHYS",
        "CHEM",
        "BIOL",
        "HIST",
        "MUSI",
        "ECON",
        "ARCH",
    }
    # A column a person excluded has no values in the graph: an empty page, not an error.
    assert client.get(f"{built}/values", params={"table": "offerings", "column": "term"}).json()["total"] == 0
    assert client.get(f"{built}/values", params=where | {"limit": 501}).status_code == 422


def test_a_value_is_found_in_every_column_that_holds_it_and_by_a_word_of_it(client: TestClient, built: str) -> None:
    """Exactly what was typed, whatever its case, in each column; then other values holding a word of it."""
    exact = client.get(f"{built}/search", params={"q": "math"}).json()
    homes = {(h["table"], h["column"], h["stored"]) for h in exact["exact"]}
    assert homes == {
        ("departments", "dept_code", "MATH"),
        ("courses", "dept_code", "MATH"),
        ("offerings", "offer_dept", "MATH"),
    }
    assert all(h["rows"] > 0 and h["role"] == "category" for h in exact["exact"])

    words = client.get(f"{built}/search", params={"q": "Department 7"}).json()
    assert [h["stored"] for h in words["exact"]] == ["Department 7"]
    similar = [hit["value"] for hit in words["similar"]]
    assert similar and "department 7" not in similar and all("department" in v for v in similar)
    assert all(hit["homes"] for hit in words["similar"]) and len(similar) <= 10

    # What is typed never reaches the store's search as its own syntax.
    odd = client.get(f"{built}/search", params={"q": 'math") OR (*:* AND NOT "'})
    assert odd.status_code == 200 and odd.json()["exact"] == []
    assert client.get(f"{built}/search", params={"q": "zzzzqq"}).json() == {
        "query": "zzzzqq",
        "exact": [],
        "similar": [],
    }


def test_what_is_not_in_the_graph_is_said_not_guessed(client: TestClient, built: str) -> None:
    """A table or a column that is not there, a build with no store, and an id that is not one."""
    for path, params in (
        ("table", {"name": "payroll"}),
        ("values", {"table": "payroll", "column": "x"}),
        ("values", {"table": "courses", "column": "x"}),
        ("joins", {"table": "payroll"}),
    ):
        answer = client.get(f"{built}/{path}", params=params)
        assert (answer.status_code, answer.json()["error"]["code"]) == (404, "not_in_graph")
    missing = client.get(f"/v1/stores/{CONNECTION}/{uuid.uuid4()}/tables")
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "no_store")
    assert client.get(f"/v1/stores/{CONNECTION}/..%2F..%2Fetc/tables").status_code in (404, 422)
    assert client.get("/v1/stores/not-an-id/also-not/tables").status_code == 422


def test_nothing_is_answered_or_opened_without_the_token(client: TestClient, built: str, data_dir: Path) -> None:
    """No token, a wrong one, or a reader with none set: refused before any store is touched."""
    for headers in ({"Authorization": ""}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN[:-1]}):
        for path in ("tables", "joins", "search?q=math", "table?name=courses", "values?table=courses&column=title"):
            answer = client.get(f"{built}/{path}", headers=headers)
            assert (answer.status_code, answer.json()["error"]["code"]) == (401, "not_allowed")
    assert client.app.state.stores.open_now == [], "a request that was refused opened nothing"  # type: ignore[attr-defined]
    assert client.get(f"{built}/tables").status_code == 200

    unset = create_app(ReaderSettings(data_dir, ""))
    with TestClient(unset) as nobody:
        assert nobody.get(f"{built}/tables", headers={"Authorization": "Bearer "}).status_code == 401
        assert nobody.get(f"{built}/tables").status_code == 401
        # Health needs no token, and says nothing about any graph.
        assert nobody.get("/health").json() == {"status": "ok", "data_directory": True, "open_stores": 0}


def test_only_the_most_recently_used_stores_stay_open(
    client: TestClient,
    data_dir: Path,
    school_settings: ConnectionSettings,
) -> None:
    """With room for two: a third opened closes the one used longest ago, which opens again when asked for."""
    opened = client.app.state.stores  # type: ignore[attr-defined]
    ids = [build_store(data_dir, school_settings, uuid.uuid4()) for _ in range(3)]
    folders = sorted(p for p in (data_dir / "stores").iterdir())
    address = {b: f"/v1/stores/{f.name}/{b}" for f in folders for b in ids if (f / str(b)).is_dir()}
    first, second, third = ids

    assert client.get(f"{address[first]}/tables").status_code == 200
    assert client.get(f"{address[second]}/tables").status_code == 200
    assert client.get(f"{address[first]}/joins").status_code == 200, "used again: now the most recent"
    assert client.get(f"{address[third]}/tables").status_code == 200
    assert [build for _, build in opened.open_now] == [first, third]
    assert client.get(f"{address[second]}/tables").status_code == 200, "closed, and opened again when asked for"
    assert [build for _, build in opened.open_now] == [third, second]


def test_a_graph_built_again_is_read_under_its_new_build_and_the_old_one_still_answers(
    client: TestClient,
    data_dir: Path,
    school_settings: ConnectionSettings,
) -> None:
    """A rebuild writes beside the store in use. A reader holding the old one is not disturbed by it."""
    old = build_store(data_dir, school_settings)
    assert client.get(f"/v1/stores/{CONNECTION}/{old}/tables").status_code == 200
    new = build_store(
        data_dir, school_settings, decisions=Decisions(excluded_columns=frozenset({("courses", "title")}))
    )

    def title(build: uuid.UUID) -> dict:
        body = client.get(f"/v1/stores/{CONNECTION}/{build}/table", params={"name": "courses"}).json()
        return next(c for c in body["columns"] if c["name"] == "title")

    assert title(new)["excluded"] is True and title(old)["excluded"] is False
    # The builder then removes the older store: it is simply gone when next asked for by a fresh reader.
    stores.remove_store(data_dir, CONNECTION, old)
    assert title(new)["excluded"] is True


def test_a_store_of_another_format_is_said_to_need_building_again(
    client: TestClient,
    data_dir: Path,
    school_settings: ConnectionSettings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It is there and cannot be read: not "no graph", and not a failure nobody can act on."""
    from graph_task_factory.engine.graph import store as store_module

    build = build_store(data_dir, school_settings)
    monkeypatch.setattr(store_module, "FORMAT", 99)
    answer = client.get(f"/v1/stores/{CONNECTION}/{build}/tables")
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "store_unreadable")
    assert "Build it again" in answer.json()["error"]["message"]


def test_the_readers_settings_come_from_the_environment(tmp_path: Path) -> None:
    """The data directory is required; the token stays out of the settings' text; the limit must be a number."""
    read = ReaderSettings.from_env(
        {"GTF_DATA_DIR": str(tmp_path), "GTF_READER_TOKEN": " secret-token ", "GTF_READER_OPEN_STORES": "5"}
    )
    assert (read.data_dir, read.token, read.open_stores) == (tmp_path, "secret-token", 5)
    assert "secret-token" not in repr(read)
    assert ReaderSettings.from_env({"GTF_DATA_DIR": str(tmp_path)}).open_stores == 3
    for bad in ({}, {"GTF_DATA_DIR": str(tmp_path), "GTF_READER_OPEN_STORES": "0"}):
        with pytest.raises(SettingsError, match="GTF_"):
            ReaderSettings.from_env(bad)


def test_a_table_carries_its_linked_codes_with_the_first_of_their_meanings(
    client: TestClient, data_dir: Path, sales_paths: tuple[Path, Path]
) -> None:
    """The sales graph links its regions' codes to their names; a rejected pair is listed as rejected, without
    meanings; a table that links nothing has none (docs/product/R17.md)."""
    settings = ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))
    rejected = frozenset({(("customers", "customer_ref"), ("customers", "customer_name"))})
    build = build_store(data_dir, settings, decisions=Decisions(rejected_descriptions=rejected))
    base = f"/v1/stores/{CONNECTION}/{build}/table"
    (regions,) = client.get(base, params={"name": "regions"}).json()["describes"]
    assert (regions["code"], regions["description"], regions["status"], regions["codes"]) == (
        "region_cd",
        "region_name",
        "linked",
        6,
    )
    assert regions["meanings"][0] == {"code": "CE", "meaning": "Central"} and len(regions["meanings"]) == 6
    (customers,) = client.get(base, params={"name": "customers"}).json()["describes"]
    assert (customers["status"], customers["codes"], customers["meanings"]) == ("rejected", 0, [])
    assert client.get(base, params={"name": "orders"}).json()["describes"] == []
