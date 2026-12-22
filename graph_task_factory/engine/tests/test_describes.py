"""Codes and what they mean (GRF-9): the build links a code column to its description; outlines read it."""

from __future__ import annotations

from pathlib import Path

import pytest

from graph_task_factory.engine.checks import Context, Draft, sql_follows_the_outline
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import BuildOptions, GraphStore, build_graph
from graph_task_factory.engine.graph import describes as D
from graph_task_factory.engine.graph.decisions import Decisions
from graph_task_factory.engine.graph.store import ColumnFacts
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, DataType
from graph_task_factory.engine.stages import outline as O
from graph_task_factory.engine.stages.outline import OutlineOptions, Shape, draw_outlines
from graph_task_factory.engine.stages.validate import scope_from_store
from graph_task_factory.engine.tests.test_pipeline import sql_for

REGIONS = (("regions", "region_cd"), ("regions", "region_name"))
MEANINGS = {"NO": "North", "SO": "South", "EA": "East", "WE": "West", "CE": "Central", "IS": "Islands"}


def rebuilt(sales_paths: tuple[Path, Path], tmp_path: Path, **options: object):  # noqa: ANN201
    db = sales_paths[0]
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector:
        return build_graph(connector, tmp_path / "again", "sales", BuildOptions(**options))  # type: ignore[arg-type]


def test_a_small_table_s_unique_code_is_linked_to_its_description_with_each_meaning(
    sales_paths: tuple[Path, Path],
) -> None:
    """regions (6 rows) is joined to by customers' region codes and says what each means; customers (60 rows) is
    joined to by orders and its names stand for its keys. orders is joined to by nothing, and is no lookup."""
    with GraphStore.open(sales_paths[1]) as store:
        found = {(d["table"], d["code"]): d for d in store.describes()}
    assert set(found) == {("regions", "region_cd"), ("customers", "customer_ref")}
    regions = found[("regions", "region_cd")]
    assert (regions["description"], regions["status"], regions["meanings"]) == ("region_name", "linked", MEANINGS)
    assert found[("customers", "customer_ref")]["description"] == "customer_name"


def test_a_pair_a_person_rejected_is_kept_as_rejected_read_from_nothing_and_never_used(
    sales_paths: tuple[Path, Path], tmp_path: Path
) -> None:
    """Handed to every build, so it holds after a rebuild; and a rejection of a pair the rules no longer find is
    said to have nothing to apply to."""
    gone = (("regions", "region_cd"), ("regions", "nowhere"))
    report = rebuilt(sales_paths, tmp_path, decisions=Decisions(rejected_descriptions=frozenset({REGIONS, gone})))
    assert (report.codes_described, report.descriptions_rejected) == (1, 1)
    assert report.decisions_not_applied == ("the description regions.nowhere of regions.region_cd: no longer found",)
    with GraphStore.open(tmp_path / "again") as store:
        regions = next(d for d in store.describes() if d["table"] == "regions")
        assert (regions["status"], regions["meanings"]) == ("rejected", {})
        outlines = draw_outlines(store, OutlineOptions(count=150)).outlines
    assert not any(f.lookup and "regions" in (f.table, (f.through or ("",))[0]) for o in outlines for f in o.filters)


def test_meanings_not_read_within_the_cap_are_reported_and_link_nothing(
    sales_paths: tuple[Path, Path], tmp_path: Path
) -> None:
    """With no query left for them, the pairs are named as not read; nothing is linked without its meanings. The
    meanings are read last, one statement for each pair."""
    whole = rebuilt(sales_paths, tmp_path / "whole")
    # The cap counts what the build sends after reading the schema.
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))) as connector:
        connector.read_schema()
        schema_queries = connector.queries_sent
    capped = whole.queries - schema_queries - whole.codes_described
    report = rebuilt(sales_paths, tmp_path, max_queries=capped)
    assert report.codes_described == 0 and len(report.descriptions_not_read) == whole.codes_described == 2
    assert all("query cap" in why for why in report.descriptions_not_read)


def facts(table: str, column: str, **given: object) -> ColumnFacts:
    known = {"role": "category", "role_reason": "", "rows_read": 6, "non_null": 6, "distinct": 6, "avg_length": 2.0}
    return ColumnFacts(table=table, column=column, **{**known, **given})  # type: ignore[arg-type]


JOIN = {"from_table": "f", "from_column": "code", "to_table": "t", "to_column": "code", "origin": "declared"}
TEXT = {("t", "code"): DataType.TEXT, ("t", "said"): DataType.TEXT, ("t", "n"): DataType.INTEGER}


@pytest.mark.parametrize(
    ("code", "said", "rows", "linked"),
    [
        ({}, {"avg_length": 6.0}, 6, True),
        ({}, {"avg_length": 6.0}, D.LOOKUP_MAX_ROWS + 1, False),
        ({"distinct": 5}, {"avg_length": 6.0}, 6, False),
        ({"sampled": True}, {"avg_length": 6.0}, 6, False),
        ({}, {"avg_length": 6.0, "distinct": 2}, 6, False),
        ({}, {"avg_length": 1.0}, 6, False),
        ({}, {"avg_length": 6.0, "personal_data": "name: name"}, 6, False),
        ({"personal_data": "values: email"}, {"avg_length": 6.0}, 6, False),
        ({}, {"avg_length": 6.0, "role": "free_text"}, 6, False),
    ],
)
def test_only_a_unique_code_of_a_small_table_read_whole_is_linked_to_a_varied_longer_name_or_category(
    code: dict, said: dict, rows: int, linked: bool
) -> None:
    """Each rule in turn: a table too large, a code not unique or read from a sample, a description shared by many
    codes, shorter than the codes, off limits, or not a name or a category, and a code column off limits."""
    found = D.candidates(
        [facts("t", "code", **code), facts("t", "said", **said)], [JOIN], TEXT, {"t": rows}, trust_from=0.8
    )
    assert found == ([(("t", "code"), ("t", "said"))] if linked else [])


def test_a_join_too_weak_to_make_tasks_links_no_code_and_the_most_varied_description_is_taken() -> None:
    """Only a join that may be used makes a lookup; of two descriptions, the one with more values."""
    weak = {**JOIN, "origin": "inferred", "confidence": 0.5}
    pair = [facts("t", "code"), facts("t", "said", avg_length=6.0)]
    assert D.candidates(pair, [weak], TEXT, {"t": 6}, trust_from=0.8) == []
    two = [*pair, facts("t", "other", avg_length=9.0, distinct=6), facts("t", "said", avg_length=6.0, distinct=6)]
    types = {**TEXT, ("t", "other"): DataType.TEXT}
    assert D.candidates(two[:2] + [two[2]], [JOIN], types, {"t": 6}, 0.8) == [(("t", "code"), ("t", "other"))]


def test_a_code_is_read_through_its_lookup_on_the_code_or_on_its_meaning(sales_paths: tuple[Path, Path]) -> None:
    """A filter on customers' region code says what the code means, or filters the regions' name instead through
    the join; the outline is marked as reading a lookup, and check 9 passes SQL written as it says. A filter
    outline reads a meaning only on the code, since it stays in one table (docs/product/R17.md)."""
    db, store_path = sales_paths
    with GraphStore.open(store_path) as store:
        scope = scope_from_store(store)
        outlines = draw_outlines(store, OutlineOptions(count=200)).outlines
    looked = [(o, f) for o in outlines for f in o.filters if f.lookup and f.column in ("region_cd", "region_name")]
    assert {f.lookup for _, f in looked} == {"code", "meaning"}
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector:
        for o, f in looked:
            assert o.facets.lookup
            if f.lookup == "code":
                assert (f.table, f.column, f.through) == ("customers", "region_cd", ("regions", "region_name"))
                assert f.means == MEANINGS[f.value] and f"means '{f.means}'" in o.describe()
            else:
                assert o.shape is not Shape.FILTER and "regions" in o.tables
                assert (f.table, f.column, f.through) == ("regions", "region_name", ("customers", "region_cd"))
                assert f.value == MEANINGS[f.means]
                assert any((j.from_table, j.to_table) == ("customers", "regions") for j in o.joins)
            context = Context(connector=connector, scope=scope, outline=o)
            assert sql_follows_the_outline.check(Draft(question="Q?", sql=sql_for(o)), context).passed


def test_lookups_read_as_none_where_stored_before_them_and_count_towards_difficulty() -> None:
    """Facets and filters stored before lookups read as reading none; a lookup is a point of difficulty."""
    stored = O.OutlineFilter.model_validate(
        {"table": "t", "column": "c", "value": "v", "rows": 5, "homes": 1, "spelling": "code"}
    )
    assert (stored.lookup, stored.means, stored.through) == ("", "", None)
    facets = O.Facets.model_validate(
        {"joins": 0, "value_ambiguity": 1, "code_spelling": True, "shape": "filter", "difficulty": "easy"}
    )
    assert not facets.lookup
    assert O.difficulty(1, 1, False) == "easy" and O.difficulty(1, 1, False, lookup=True) == "medium"


def test_of_two_columns_found_to_describe_each_other_one_pair_is_kept() -> None:
    """Each unique and as long as the other, and each joined to: the code is the first by name."""
    both = [facts("t", "code", avg_length=4.0), facts("t", "said", avg_length=4.0)]
    joins = [JOIN, {**JOIN, "to_column": "said", "from_column": "said"}]
    assert D.candidates(both, joins, TEXT, {"t": 6}, 0.8) == [(("t", "code"), ("t", "said"))]
