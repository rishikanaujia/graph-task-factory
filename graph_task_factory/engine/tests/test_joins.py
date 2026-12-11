"""Inferring joins: what proposes a pair of columns, how it is scored, and what a build writes."""

from __future__ import annotations

from pathlib import Path

import pytest

from graph_task_factory.engine import cli
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import BuildOptions, GraphStore, build_graph
from graph_task_factory.engine.graph import joins as J
from graph_task_factory.engine.graph.store import ColumnFacts
from graph_task_factory.engine.models import (
    ColumnInfo,
    ConnectionSettings,
    DatabaseType,
    DataType,
    SchemaInfo,
    TableInfo,
)


def fact(
    table: str,
    column: str,
    role: str = "identifier",
    distinct: int = 100,
    non_null: int = 1000,
    **more: object,
) -> ColumnFacts:
    return ColumnFacts(
        table=table, column=column, role=role, role_reason="", distinct=distinct, non_null=non_null, **more
    )  # type: ignore[arg-type]


def measured(a: int, a_in_b: int, b: int, b_in_a: int, source: str = "graph") -> J.Measured:
    return J.Measured(a, a_in_b, b, b_in_a, source)


def _schema(tables: dict[str, list[str]]) -> SchemaInfo:
    return SchemaInfo(
        database_type=DatabaseType.SQLITE,
        database="x",
        tables=tuple(
            TableInfo(
                name=name,
                is_view=False,
                columns=tuple(
                    ColumnInfo(name=c, data_type=DataType.TEXT, native_type="text", nullable=True, position=i + 1)
                    for i, c in enumerate(columns)
                ),
            )
            for name, columns in tables.items()
        ),
    )


# ---------------------------------------------------------------- proposing pairs


def test_columns_with_the_same_name_in_different_tables_are_paired() -> None:
    """Three tables sharing a name give three pairs; case is ignored; one table alone gives none."""
    facts = [fact("a", "TERM_CODE"), fact("b", "term_code"), fact("c", "Term_Code"), fact("a", "only_here")]
    pairs, noise = J.name_candidates(facts, table_count=3)
    assert [(p.a, p.b, p.evidence) for p in pairs] == [
        (("a", "TERM_CODE"), ("b", "term_code"), "name"),
        (("a", "TERM_CODE"), ("c", "Term_Code"), "name"),
        (("b", "term_code"), ("c", "Term_Code"), "name"),
    ]
    assert noise == []


def test_measures_dates_free_text_and_empty_columns_are_never_paired() -> None:
    """Only identifier, category and name columns with values can be one side of a join."""
    facts = [fact("a", "x", role=r) for r in ("measure", "date", "free_text", "empty", "other", "unprofiled")]
    facts += [fact("b", "x"), fact("c", "x", non_null=0)]
    assert J.name_candidates(facts, table_count=3)[0] == []


def test_a_name_in_too_many_tables_is_noise_and_proposes_nothing() -> None:
    """A name in 4 of 10 tables is set aside and reported; one in 3 of 10 is paired."""
    facts = [fact(f"t{i}", "load_user") for i in range(4)] + [fact(f"t{i}", "term") for i in range(3)]
    pairs, noise = J.name_candidates(facts, table_count=10)
    assert noise == ["load_user"]
    assert len(pairs) == 3 and all(p.a[1] == "term" for p in pairs)


def test_in_a_small_database_no_name_is_noise() -> None:
    """With fewer than ten tables the share means nothing: two of three tables sharing a name is a join."""
    pairs, noise = J.name_candidates([fact("a", "code"), fact("b", "code")], table_count=3)
    assert len(pairs) == 1 and noise == []


def test_a_column_named_for_another_tables_key_is_paired_with_it() -> None:
    """orders.customer_id with customers.id; the table may be singular or plural, in either case style."""
    schema = _schema({"customers": ["id", "name"], "orders": ["order_no", "customer_id"], "OrderLine": ["orderId"]})
    facts = [fact(t.name, c.name) for t in schema.tables for c in t.columns]
    found = J.key_name_candidates(schema, facts)
    assert [(c.a, c.b, c.evidence) for c in found] == [(("orders", "customer_id"), ("customers", "id"), "key name")]


def test_key_names_need_a_matching_table_and_a_key_word() -> None:
    """`owner_id` has no table `owner`; `customer_name` does not end in a key word. Neither is paired."""
    schema = _schema({"customers": ["id", "name"], "orders": ["owner_id", "customer_name"]})
    facts = [fact(t.name, c.name) for t in schema.tables for c in t.columns]
    assert J.key_name_candidates(schema, facts) == []


def test_differently_named_columns_are_paired_when_their_values_nearly_all_match() -> None:
    """9 of the smaller side's 10 values shared: paired. 8 of 10: not. Same-named pairs are left to names."""
    a, b, c, d = ("t1", "offer_dept"), ("t2", "dept_code"), ("t3", "other"), ("t4", "dept_code")
    shared = {(a, b): 9, (a, c): 8, (b, d): 10}
    distinct = {a: 10, b: 40, c: 10, d: 10}
    found = J.value_candidates(shared, distinct, already=set())
    assert [(x.a, x.b, x.evidence) for x in found] == [(a, b, "values")]


def test_two_flag_columns_are_not_paired_by_values() -> None:
    """Y and N in two columns overlap completely, but two values are too few to mean anything."""
    a, b = ("t1", "is_open"), ("t2", "has_fee")
    assert J.value_candidates({(a, b): 2}, {a: 2, b: 2}, already=set()) == []


def test_a_pair_already_proposed_is_not_proposed_again_by_values() -> None:
    """A pair the names found is not repeated."""
    a, b = ("t1", "x"), ("t2", "y")
    assert J.value_candidates({(a, b): 50}, {a: 50, b: 50}, already={frozenset((a, b))}) == []


# ---------------------------------------------------------------- scoring


def test_a_foreign_key_to_a_unique_key_scores_one() -> None:
    """Every value of the many side is in the unique side, however little of the key is used."""
    score = J.confidence("name", measured(8, 8, 144, 8), unique_a=False, unique_b=True, distinct_a=8, distinct_b=144)
    assert score == 1.0


def test_two_repeating_columns_score_lower_than_a_key() -> None:
    """Neither side unique: full overlap scores 0.85, not 1."""
    score = J.confidence("name", measured(300, 300, 300, 300), False, False, 300, 300)
    assert score == 0.85


def test_two_flags_score_too_low_to_keep() -> None:
    """Y and N in both columns, neither unique: complete overlap, almost no confidence."""
    score = J.confidence("name", measured(2, 2, 2, 2), False, False, 2, 2)
    assert score < J.KEEP_FLOOR


def test_a_small_lookup_table_is_not_mistaken_for_flags() -> None:
    """Six region codes joined to a six-row regions table: few values, but one side is unique."""
    assert J.confidence("name", measured(6, 6, 6, 6), False, True, 6, 6) == 1.0


def test_values_alone_score_a_little_lower_and_partial_overlap_scores_its_share() -> None:
    """No support from the names costs a tenth; 70% overlap scores 0.7 against a unique key."""
    assert J.confidence("values", measured(10, 10, 40, 10), False, True, 10, 40) == 0.9
    assert J.confidence("name", measured(10, 7, 40, 7), False, True, 10, 40) == 0.7
    assert J.confidence("name", measured(0, 0, 0, 0), False, True, 0, 0) == 0.0


def test_a_join_points_from_the_many_side_to_the_unique_side() -> None:
    """Whichever order the pair was proposed in, `from` is the side that repeats."""
    many = fact("rooms", "building_key", distinct=200, non_null=9000)
    one = fact("buildings", "building_key", distinct=240, non_null=240)
    for a, b in ((many, one), (one, many)):
        candidate = J.Candidate((a.table, a.column), (b.table, b.column), "name")
        m = measured(200, 200, 240, 200) if a is many else measured(240, 200, 200, 200)
        join = J.make_join(candidate, m, a, b)
        assert join is not None
        assert (join.from_table, join.to_table, join.cardinality) == ("rooms", "buildings", "many_to_one")
        assert (join.overlap_from, join.overlap_to, join.unique_from, join.unique_to) == (
            1.0,
            0.833,
            False,
            True,
        )
        assert join.confidence == 1.0 and join.shared == 200


def test_cardinality_follows_uniqueness_and_a_sampled_profile_is_never_unique() -> None:
    """Both unique: one to one. Neither: many to many. A sampled column cannot be shown to be unique."""
    u1, u2 = fact("a", "k", distinct=50, non_null=50), fact("b", "k", distinct=50, non_null=50)
    r1, r2 = fact("c", "k", distinct=50, non_null=500), fact("d", "k", distinct=50, non_null=500)
    sampled = fact("e", "k", distinct=50, non_null=50, sampled=True)
    m = measured(50, 50, 50, 50)
    assert J.make_join(J.Candidate(("a", "k"), ("b", "k"), "name"), m, u1, u2).cardinality == "one_to_one"
    assert J.make_join(J.Candidate(("c", "k"), ("d", "k"), "name"), m, r1, r2).cardinality == "many_to_many"
    assert J.make_join(J.Candidate(("a", "k"), ("e", "k"), "name"), m, u1, sampled).cardinality == "many_to_one"


def test_a_pair_the_data_does_not_support_is_no_join() -> None:
    """4% of values in common: nothing is kept."""
    a, b = fact("p", "full_name", "name", 9000, 9500), fact("q", "full_name", "name", 9000, 10000)
    assert (
        J.make_join(J.Candidate(("p", "full_name"), ("q", "full_name"), "name"), measured(1000, 40, 1000, 40), a, b)
        is None
    )


# ---------------------------------------------------------------- measuring in the source


def test_overlap_counts_each_sides_values_found_in_the_other(school_settings: ConnectionSettings) -> None:
    """Offerings use 8 of the 12 departments: all 8 are found, and 8 of the 12 the other way."""
    with connect(school_settings) as connector:
        found = connector.overlap("offerings", "offer_dept", "departments", "dept_code", sample=1000)
        assert (found.looked_a, found.found_a_in_b, found.looked_b, found.found_b_in_a) == (8, 8, 12, 8)
        assert not found.sampled
        cut = connector.overlap("offerings", "offering_ref", "courses", "course_no", sample=10)
        assert cut.looked_a == 10 and cut.sampled
        # A whole number against the same numbers stored another way still matches.
        ids = connector.overlap("members", "team_id", "teams", "id", sample=100)
        assert (ids.looked_a, ids.found_a_in_b) == (8, 8)


# ---------------------------------------------------------------- what a build writes


@pytest.fixture
def school_joins(school_settings: ConnectionSettings, tmp_path: Path) -> tuple[Path, object, dict]:
    with connect(school_settings) as connector:
        report = build_graph(connector, tmp_path / "g", "school")
    with GraphStore.open(tmp_path / "g") as store:
        joins = store.joins()
    return (
        tmp_path / "g",
        report,
        {(j["from_table"], j["from_column"], j["to_table"], j["to_column"]): j for j in joins},
    )


def test_a_build_infers_each_kind_of_join_with_its_evidence(school_joins: tuple) -> None:
    """Same name, a name pointing at another table's key, and values alone: each found, each many to one."""
    _, _, joins = school_joins
    by_name = joins[("courses", "dept_code", "departments", "dept_code")]
    by_key = joins[("members", "team_id", "teams", "id")]
    by_values = joins[("offerings", "offer_dept", "departments", "dept_code")]
    assert (by_name["evidence"], by_name["cardinality"], by_name["confidence"], by_name["measured"]) == (
        "name", "many_to_one", 1.0, "graph"
    )  # fmt: skip
    assert (by_key["evidence"], by_key["cardinality"], by_key["confidence"], by_key["measured"]) == (
        "key name", "many_to_one", 1.0, "source"
    )  # fmt: skip
    assert (by_values["evidence"], by_values["confidence"]) == ("values", 0.9)
    assert (by_values["overlap_from"], by_values["overlap_to"]) == (1.0, 0.667)
    assert all(j["origin"] == "inferred" and j["status"] == "proposed" for j in (by_name, by_key, by_values))


def test_flags_and_unrelated_names_do_not_become_joins(school_joins: tuple) -> None:
    """Two is_active flags, and two full_name columns sharing 2 of 40 names, are not joins."""
    _, report, joins = school_joins
    pairs = {frozenset(((k[0], k[1]), (k[2], k[3]))) for k in joins}
    assert frozenset((("courses", "is_active"), ("departments", "is_active"))) not in pairs
    assert frozenset((("alumni", "full_name"), ("members", "full_name"))) not in pairs
    assert report.join_pairs > report.joins_inferred


def test_a_declared_key_is_kept_as_declared_and_not_inferred_again(school_joins: tuple) -> None:
    """child.pid -> parent.pid is in the graph once, as the database declared it."""
    _, _, joins = school_joins
    declared = joins[("child", "pid", "parent", "pid")]
    assert declared["origin"] == "declared" and declared["confidence"] is None
    assert sum(1 for k in joins if {k[0], k[2]} == {"child", "parent"}) == 1


def test_the_report_counts_joins_and_how_they_were_measured(school_joins: tuple) -> None:
    """How many joins, how many are strong enough for tasks, by which evidence, how many needed the source."""
    path, report, joins = school_joins
    inferred = [j for j in joins.values() if j["origin"] == "inferred"]
    assert report.joins_inferred == len(inferred) >= 4
    assert report.joins_trusted == sum(1 for j in inferred if j["confidence"] >= 0.8)
    assert sum(report.joins_by_evidence.values()) == report.joins_inferred
    assert {"name", "key name", "values"} <= set(report.joins_by_evidence)
    assert 0 < report.join_pairs_asked_of_source < report.join_pairs
    with GraphStore.open(path) as store:
        assert store.counts().inferred_joins == report.joins_inferred


def test_joins_can_be_read_for_one_table_and_above_a_confidence(school_joins: tuple) -> None:
    """One table: only joins that touch it. A floor drops weaker inferred joins and keeps declared ones."""
    path, _, _ = school_joins
    with GraphStore.open(path) as store:
        teams = store.joins("teams")
        strong = store.joins(min_confidence=0.95)
        everything = store.joins()
    assert teams and all("teams" in (j["from_table"], j["to_table"]) for j in teams)
    assert any(j["origin"] == "declared" for j in strong)
    assert all(j["origin"] == "declared" or j["confidence"] >= 0.95 for j in strong)
    assert len(strong) < len(everything)
    assert everything[0]["origin"] == "declared"


def test_with_inference_off_only_declared_joins_are_written(
    school_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """Switched off, the build proposes and measures nothing."""
    with connect(school_settings) as connector:
        report = build_graph(connector, tmp_path / "g", "school", BuildOptions(infer_joins=False))
    assert (report.joins_inferred, report.join_pairs) == (0, 0)
    with GraphStore.open(tmp_path / "g") as store:
        assert [j["origin"] for j in store.joins()] == ["declared"]


def test_when_the_query_cap_is_reached_unmeasured_pairs_are_reported(
    school_settings: ConnectionSettings, tmp_path: Path
) -> None:
    """With no queries left for joins, pairs that need the source are reported as not measured."""
    with connect(school_settings) as connector:
        connector.read_schema()
        schema_queries = connector.queries_sent
        generous = build_graph(connector, tmp_path / "a", "school")
        # What a build sends after reading the schema and before it looks at joins.
        without = build_graph(connector, tmp_path / "c", "school", BuildOptions(infer_joins=False))
        before_joins = without.queries - schema_queries
        tight = build_graph(connector, tmp_path / "b", "school", BuildOptions(max_queries=before_joins))
    assert tight.join_pairs_not_measured == {"the build's query cap was reached": generous.join_pairs_asked_of_source}
    assert any("queries to the source" in cap for cap in tight.caps_reached)
    assert tight.joins_inferred < generous.joins_inferred


def test_the_joins_command_lists_joins_with_their_evidence(
    school_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`graph` reports how many joins were inferred; `joins` lists them, each with its evidence."""
    store = tmp_path / "g"
    assert cli.main(["graph", "--type", "sqlite", "--database", str(school_path), "--store", str(store)]) == 0
    out = capsys.readouterr().out
    assert "Joins inferred:" in out and "are strong enough to make tasks from." in out
    assert cli.main(["joins", "--store", str(store), "--table", "departments", "--min", "0.8"]) == 0
    out = capsys.readouterr().out
    assert "1.00  courses.dept_code = departments.dept_code" in out
    assert "by name, many to one; 100% of the first side's values are in the second" in out
    assert "0.90  offerings.offer_dept = departments.dept_code" in out and "by values" in out
    assert cli.main(["joins", "--store", str(store)]) == 0
    assert "declared  child.pid = parent.pid" in capsys.readouterr().out
    assert cli.main(["joins", "--store", str(store), "--table", "nothing_here"]) == 0
    assert "No joins." in capsys.readouterr().out
