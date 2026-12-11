"""A build with profiles, roles, personal data, values, caps, scope and snapshot."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from graph_task_factory.engine import cli
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import GraphError
from graph_task_factory.engine.graph import BuildOptions, GraphStore, build_graph
from graph_task_factory.engine.graph.build import columns_signature, in_scope, snapshot_id
from graph_task_factory.engine.graph.store import normalise
from graph_task_factory.engine.models import ConnectionSettings


def _build(settings: ConnectionSettings, path: Path, **options: object):  # noqa: ANN202
    with connect(settings) as connector:
        return build_graph(connector, path, "people", BuildOptions(**options))  # type: ignore[arg-type]


def _facts(path: Path, table: str = "people") -> dict:
    with GraphStore.open(path) as store:
        return {f.column: f for f in store.column_facts(table)}


def test_every_column_gets_the_role_its_data_shows(people_settings: ConnectionSettings, tmp_path: Path) -> None:
    """One column of each kind in the fixture, each given the role it was built to show."""
    _build(people_settings, tmp_path / "g")
    roles = {name: f.role for name, f in _facts(tmp_path / "g").items()}
    assert roles == {
        "person_id": "identifier",
        "badge_code": "identifier",
        "full_name": "name",
        "segment": "category",
        "region": "category",
        # Marked as personal data before their values are read, so judged on
        # their profile alone. The role does not matter: they are never indexed.
        "email": "name",
        "contact": "name",
        "joined": "date",
        "cohort": "measure",
        "notes": "free_text",
        "unused": "empty",
        "score": "measure",
        "photo": "other",
    }


def test_only_categories_and_names_are_indexed_and_the_rest_say_why(
    people_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """Indexed: segment, region, full_name. Every other column records its reason."""
    report = _build(people_settings, tmp_path / "g")
    facts = _facts(tmp_path / "g")
    assert sorted(n for n, f in facts.items() if f.indexed) == ["full_name", "region", "segment"]
    reasons = {n: f.not_indexed_reason for n, f in facts.items() if not f.indexed}
    assert reasons == {
        "person_id": "role is identifier",
        "badge_code": "role is identifier",
        "email": "marked as personal data",
        "contact": "marked as personal data",
        "joined": "role is date",
        "cohort": "role is measure",
        "notes": "role is free_text",
        "unused": "role is empty",
        "score": "role is measure",
        "photo": "role is other",
    }
    assert all(reason for reason in reasons.values())
    assert report.roles["identifier"] == 2 and report.not_indexed["marked as personal data"] == 2


def test_personal_data_is_marked_by_name_and_by_values_and_never_indexed(
    people_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """`email` is marked by its name, `contact` by its phone-shaped values; neither is in the graph."""
    report = _build(people_settings, tmp_path / "g")
    facts = _facts(tmp_path / "g")
    assert facts["email"].personal_data == "name: email"
    assert facts["contact"].personal_data == "values: phone number"
    assert (report.personal_by_name, report.personal_by_values) == (1, 1)
    with GraphStore.open(tmp_path / "g") as store:
        assert store.values_of("people", "email") == [] and store.values_of("people", "contact") == []
        assert store.find_value("person3@example.com") == [] and store.find_value("+1 617-555-1003") == []
        everything = store._run("MATCH (v:Value) RETURN v.text AS t")
    assert not any("@example.com" in r["t"] or "617-555" in r["t"] for r in everything)


def test_with_detection_off_nothing_is_marked(people_settings: ConnectionSettings, tmp_path: Path) -> None:
    """Switched off, the step is skipped and no column is marked."""
    report = _build(people_settings, tmp_path / "g", detect_personal_data=False)
    facts = _facts(tmp_path / "g")
    assert (report.personal_by_name, report.personal_by_values) == (0, 0)
    assert facts["email"].personal_data == "" and facts["contact"].personal_data == ""


def test_values_by_shape_can_be_switched_off_alone(people_settings: ConnectionSettings, tmp_path: Path) -> None:
    """Marking by name stays; a column only its values would mark is not marked."""
    _build(people_settings, tmp_path / "g", personal_data_by_values=False)
    facts = _facts(tmp_path / "g")
    assert facts["email"].personal_data == "name: email" and facts["contact"].personal_data == ""


def test_the_words_that_mark_a_column_can_be_changed(people_settings: ConnectionSettings, tmp_path: Path) -> None:
    """With `segment` as the only word, segment is marked and left out; email is no longer marked by name."""
    _build(people_settings, tmp_path / "g", personal_data_words=("segment",))
    facts = _facts(tmp_path / "g")
    assert facts["segment"].personal_data == "name: segment" and not facts["segment"].indexed
    assert facts["email"].personal_data == "values: email address"


def test_a_value_is_one_node_however_many_columns_and_spellings_hold_it(
    people_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """'West' is in three columns and stored two ways: one value node, five homes, each with its spelling."""
    _build(people_settings, tmp_path / "g")
    with GraphStore.open(tmp_path / "g") as store:
        homes = store.find_value("west")
        assert store.find_value("  WEST ") == homes
        assert store._run("MATCH (v:Value {text: 'west'}) RETURN count(v) AS n")[0]["n"] == 1
        assert sorted(store.values_of("people", "region")) == [
            ("East", 24), ("North", 24), ("South", 24), ("WEST", 24), ("West", 24)
        ]  # fmt: skip
    assert sorted((h.table, h.column, h.stored, h.rows) for h in homes) == [
        ("people", "region", "WEST", 24),
        ("people", "region", "West", 24),
        ("teams", "region", "West", 2),
        ("western", "region", "WEST", 24),
        ("western", "region", "West", 24),
    ]
    assert normalise("  WeSt ") == "west"


def test_the_cap_per_column_cuts_a_long_list_and_says_so(people_settings: ConnectionSettings, tmp_path: Path) -> None:
    """With 50 values per column, the 120 names are cut to 50 and the column is marked truncated."""
    report = _build(people_settings, tmp_path / "g", values_per_column=50)
    facts = _facts(tmp_path / "g")
    with GraphStore.open(tmp_path / "g") as store:
        assert len(store.values_of("people", "full_name")) == 50
    assert facts["full_name"].values_truncated and not facts["segment"].values_truncated
    # The view holds 48 of the names, under the cap, so only the table's column is cut.
    assert report.columns_truncated == 1


def test_under_the_cap_per_connection_small_columns_go_first(
    people_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """With room for 30 values, every category is indexed and the long name columns are left out."""
    report = _build(people_settings, tmp_path / "g", values_per_connection=30)
    people, teams = _facts(tmp_path / "g"), _facts(tmp_path / "g", "teams")
    assert people["segment"].indexed and people["region"].indexed and teams["team_name"].indexed
    assert not people["full_name"].indexed
    assert people["full_name"].not_indexed_reason == "the cap on values per connection was reached"
    assert report.counts.value_edges <= 30
    assert any("30 values per connection" in cap for cap in report.caps_reached)
    assert report.values_wanted > 30


def test_the_query_cap_stops_the_build_reading_and_is_reported(
    people_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """With 4 queries allowed after the schema, later columns are left out with the reason."""
    with connect(people_settings) as connector:
        connector.read_schema()
        schema_queries = connector.queries_sent
    report = _build(people_settings, tmp_path / "g", max_queries=4)
    assert report.queries <= schema_queries + 4
    assert any("4 queries" in cap for cap in report.caps_reached)
    with GraphStore.open(tmp_path / "g") as store:
        facts = store.column_facts()
    assert any(f.not_indexed_reason == "the build's query cap was reached" for f in facts)
    assert all(f.indexed or f.not_indexed_reason for f in facts)


def test_a_table_over_the_row_limit_is_read_from_a_sample(people_settings: ConnectionSettings, tmp_path: Path) -> None:
    """With a limit of 50 rows, the 120-row table is sampled, says so, and its values are marked sampled."""
    report = _build(people_settings, tmp_path / "g", sample_above_rows=50)
    facts = _facts(tmp_path / "g")
    assert "people" in report.tables_sampled and "teams" not in report.tables_sampled
    assert facts["segment"].sampled and facts["segment"].rows_read == 50
    with GraphStore.open(tmp_path / "g") as store:
        sampled = store._run(
            "MATCH (c:Column {table: 'people', name: 'segment'})-[h:HAS_VALUE]->() RETURN h.sampled AS s"
        )
    assert sampled and all(r["s"] for r in sampled)


def test_a_long_value_is_not_indexed(people_settings: ConnectionSettings, tmp_path: Path) -> None:
    """With values limited to 4 characters, 'North' and 'South' are left out and 'West' and 'East' kept."""
    _build(people_settings, tmp_path / "g", max_value_length=4)
    with GraphStore.open(tmp_path / "g") as store:
        assert sorted(v for v, _ in store.values_of("people", "region")) == ["East", "WEST", "West"]


def test_the_scope_limits_what_is_read_and_written(people_settings: ConnectionSettings, tmp_path: Path) -> None:
    """With only `teams` in scope, the store holds one table and nothing of the others."""
    report = _build(people_settings, tmp_path / "g", scope=("teams",))
    assert report.counts.tables == 1
    with GraphStore.open(tmp_path / "g") as store:
        assert [t.name for t in store.read_schema().tables] == ["teams"]
        assert store.find_value("ENT") == []


def test_a_scope_naming_a_table_that_does_not_exist_is_refused(
    people_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """A misspelt table is an error, not a silently smaller graph; no store is left behind."""
    with pytest.raises(GraphError, match="Not in the database: nope"):
        _build(people_settings, tmp_path / "g", scope=("teams", "nope"))
    assert not (tmp_path / "g").exists()
    with connect(people_settings) as connector:
        assert in_scope(connector.read_schema(), None).tables


def test_the_snapshot_changes_when_data_or_shape_changes_and_not_otherwise(
    people_settings: ConnectionSettings, people_path: Path, tmp_path: Path
) -> None:
    """Unchanged data gives the same snapshot; a changed row or an added column gives a new one."""
    first = _build(people_settings, tmp_path / "g").snapshot
    assert _build(people_settings, tmp_path / "g").snapshot == first
    assert first.startswith("s-") and len(first) == 9

    conn = sqlite3.connect(people_path)
    conn.execute("UPDATE teams SET region = 'East' WHERE team_cd = 'A'")
    conn.commit()
    after_data = _build(people_settings, tmp_path / "g").snapshot
    conn.execute("ALTER TABLE teams ADD COLUMN lead TEXT")
    conn.commit()
    conn.close()
    after_shape = _build(people_settings, tmp_path / "g").snapshot
    assert len({first, after_data, after_shape}) == 3


def test_the_snapshot_records_each_tables_rows_checksum_and_shape(
    people_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """Tables carry an exact row count, a checksum and a signature; a view has no checksum."""
    report = _build(people_settings, tmp_path / "g")
    with GraphStore.open(tmp_path / "g") as store:
        tables = {t["name"]: t for t in store.snapshot_tables()}
        assert store.source()["snapshot"] == report.snapshot
        schema = store.read_schema()
    assert tables["people"]["rows"] == 120 and tables["teams"]["rows"] == 3
    assert tables["people"]["checksum"] and tables["western"]["checksum"] is None
    assert report.tables_without_checksum == ("western",)
    assert tables["teams"]["signature"] == columns_signature(next(t for t in schema.tables if t.name == "teams"))
    assert snapshot_id(list(tables.values())) == report.snapshot


def test_a_table_over_the_checksum_limit_is_tracked_by_row_count(
    people_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """With checksums limited to 10 rows, the 120-row table has none and is listed."""
    report = _build(people_settings, tmp_path / "g", checksum_max_rows=10)
    assert "people" in report.tables_without_checksum and "teams" not in report.tables_without_checksum


def test_the_graph_command_reports_roles_values_and_what_was_left_out(
    people_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The report names the snapshot, the values indexed, each role, each reason, and personal data."""
    store = tmp_path / "g"
    assert cli.main(["graph", "--type", "sqlite", "--database", str(people_path), "--store", str(store)]) == 0
    out = capsys.readouterr().out
    assert "Snapshot s-" in out and "3 tables and views, 18 columns" in out
    assert "distinct values indexed from" in out
    assert "marked as personal data" in out and "role is identifier" in out
    assert "Marked as personal data: 1 by name, 1 by values" in out
    assert "person3@example.com" not in out


def test_the_graph_command_takes_a_scope(people_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--tables limits the graph to the tables named."""
    args = ["graph", "--type", "sqlite", "--database", str(people_path), "--store", str(tmp_path / "g")]
    assert cli.main([*args, "--tables", "teams, western"]) == 0
    assert "2 tables and views, 5 columns" in capsys.readouterr().out
    assert cli.main([*args, "--tables", "missing"]) == cli.EXIT_FAILED
    assert "Not in the database: missing" in capsys.readouterr().err


def test_the_find_command_lists_every_column_holding_a_value(
    people_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`find` shows each column with the spelling stored there, and says when nothing holds the value."""
    store = tmp_path / "g"
    cli.main(["graph", "--type", "sqlite", "--database", str(people_path), "--store", str(store)])
    capsys.readouterr()
    assert cli.main(["find", "--store", str(store), "west"]) == 0
    out = capsys.readouterr().out
    assert "'west' is stored in 5 columns:" in out and "teams.region" in out and "as 'WEST'" in out
    assert cli.main(["find", "--store", str(store), "nowhere"]) == 0
    assert "No indexed column holds 'nowhere'." in capsys.readouterr().out
    assert cli.main(["find", "--store", str(tmp_path / "absent"), "x"]) == cli.EXIT_FAILED
