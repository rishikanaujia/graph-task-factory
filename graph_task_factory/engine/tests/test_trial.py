"""Trying an outline against the database before a model is asked about it (docs/product/R17.md, section 6)."""

from __future__ import annotations

import shutil
import statistics
from collections.abc import Iterator
from pathlib import Path

import pytest

from graph_task_factory.engine import sql
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm import ScriptedLLM
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.stages.outline import (
    Facets,
    FilterKind,
    Outline,
    OutlineFilter,
    OutlineJoin,
    OutlineOptions,
    OutlineReturn,
    Shape,
    draw_outlines,
)
from graph_task_factory.engine.stages.propose import Intent, designer_prompt, propose
from graph_task_factory.engine.stages.trial import Trying, query_for, try_outline
from graph_task_factory.engine.stages.validate import scope_from_store

SAMPLE = Path(__file__).resolve().parents[3] / "examples"

TO_CUSTOMERS = OutlineJoin(
    from_table="orders",
    from_column="customer_ref",
    to_table="customers",
    to_column="customer_ref",
    origin="inferred",
    confidence=1.0,
)


def plain(table: str, column: str, value: str, kind: FilterKind = FilterKind.EQUALS, *others: str) -> OutlineFilter:
    return OutlineFilter(
        table=table, column=column, value=value, rows=1, homes=1, spelling="code", kind=kind, others=others
    )


def counted(*filters: OutlineFilter, group: tuple[str, str] = ("orders", "status"), at_least: int | None = None):  # noqa: ANN201
    """A count of orders for each group, with the filters given and the join to customers when one needs it."""
    joined = any(f.table == "customers" for f in filters) or group[0] == "customers"
    return Outline(
        shape=Shape.AGGREGATE,
        root="orders",
        tables=("orders", "customers") if joined else ("orders",),
        joins=(TO_CUSTOMERS,) if joined else (),
        filters=filters,
        returns=OutlineReturn(columns=(group,), function="count", at_least=at_least),
        facets=Facets(
            joins=int(joined), value_ambiguity=1, code_spelling=True, shape=Shape.AGGREGATE, difficulty="easy"
        ),
        signature="test",
    )


@pytest.fixture
def trying(sales_paths: tuple[Path, Path]) -> Iterator[Trying]:
    db, store_path = sales_paths
    with GraphStore.open(store_path) as store:
        scope = scope_from_store(store)
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector:
        yield Trying(connector, scope)


def test_an_outline_whose_query_returns_rows_and_whose_every_condition_matters_is_kept_as_it_is(
    trying: Trying,
) -> None:
    """Web orders by status: rows, and without the filter the counts change. The outline is kept unchanged, and
    its query is put through checks 1, 2, 3 and 6: three queries, to plan it (check 2), to run it, and to run it
    without its one condition."""
    outline = counted(plain("orders", "channel", "Web"))
    before = trying.connector.queries_sent
    assert try_outline(outline, trying).outline == outline
    assert trying.connector.queries_sent - before == 3


def test_an_outline_whose_query_returns_nothing_is_dropped_with_check_3s_sentence(trying: Trying) -> None:
    """A value no order has: no rows, so no author could write a task of it."""
    tried = try_outline(counted(plain("orders", "channel", "Pigeon")), trying)
    assert tried.outline is None
    assert tried.reason == "Tried against the database: The query returns no rows."


def test_an_outline_with_a_filter_that_changes_nothing_is_dropped_naming_it(trying: Trying) -> None:
    """Here an order is delivered exactly when its customer is an enterprise, so each filter does nothing beside the
    other; the first taken out is named."""
    outline = counted(
        plain("orders", "status", "DELIVERED"), plain("customers", "segment", "ENT"), group=("orders", "channel")
    )
    tried = try_outline(outline, trying)
    assert tried.outline is None
    assert """Removing the condition "orders"."status" = 'DELIVERED' does not change the result""" in tried.reason


def test_an_outline_with_a_value_of_a_list_that_changes_nothing_is_dropped_naming_the_value(trying: Trying) -> None:
    """Customers in the north are all enterprise and those in the east all government: of the two regions, 'SMB'
    in the list of segments keeps nothing."""
    outline = counted(
        plain("customers", "segment", "ENT", FilterKind.ONE_OF, "SMB"),
        plain("customers", "region_cd", "NO", FilterKind.ONE_OF, "EA"),
        group=("orders", "channel"),
    )
    tried = try_outline(outline, trying)
    assert tried.outline is None and "Removing the value 'SMB' of" in tried.reason


def test_a_floor_that_leaves_no_group_out_once_filtered_drops_the_outline(trying: Trying) -> None:
    """Web orders fall evenly into the three statuses: no floor on their counts leaves a group out."""
    tried = try_outline(counted(plain("orders", "channel", "Web"), at_least=2), trying)
    assert tried.outline is None
    assert tried.reason == "Tried against the database: no floor on the groups' counts leaves a group out."


def test_a_query_that_cannot_run_drops_the_outline_and_none_is_kept_untried(trying: Trying) -> None:
    """A column the database does not have: the count for the floor fails, and so does a plain query, through
    check 2. Fail closed."""
    missing = counted(plain("orders", "nowhere", "x"), at_least=2)
    tried = try_outline(missing, trying)
    assert tried.outline is None and tried.reason.startswith("Tried against the database: the query did not run")
    tried = try_outline(counted(plain("orders", "nowhere", "x")), trying)
    assert tried.outline is None and tried.reason.startswith("Tried against the database:")


def test_a_floor_beside_filters_is_set_from_the_groups_counts_after_them(tmp_path: Path) -> None:
    """On the shipped sample, whose groups differ in size. Each floor kept is the lower median of the counts that
    the outline's query finds with its filters, and leaves a group out; some stand beside filters."""
    store_path = tmp_path / "shop.store"
    shutil.copytree(SAMPLE / "shop.store", store_path)
    settings = ConnectionSettings(type=DatabaseType.SQLITE, database=str(SAMPLE / "shop.sqlite"))
    with GraphStore.open(store_path) as store, connect(settings) as connector:
        trying = Trying(connector, scope_from_store(store))
        options = OutlineOptions(
            count=80, shapes=(Shape.AGGREGATE, Shape.RANKING), keep_groups_share=1.0, floors_beside_filters=True
        )
        kept = [t.outline for t in (try_outline(o, trying) for o in draw_outlines(store, options).outlines)]
        floors = [o for o in kept if o is not None and o.returns.at_least is not None]
        assert any(o.filters for o in floors)
        for o in floors:
            counts = [n for _, n in connector.run(query_for(o, trying, counting=True), 500).rows]
            assert o.returns.at_least == statistics.median_low(counts) > min(counts)


def test_the_outlines_query_quotes_every_name_and_is_read_only_in_each_dialect() -> None:
    """Written by code from plain names and values; a quote in a value is doubled, every name quoted, and it reads
    back as one read-only statement with the conditions it was given."""
    conditions = [
        sql.Condition("orders", "channel", "in", frozenset({"Web", "Phone"})),
        sql.Condition("orders", "status", "<>", frozenset({"OPEN"})),
        sql.Condition("customers", "segment", "=", frozenset({"O'Neil"})),
    ]
    for database_type in DatabaseType:
        text = sql.outline_query(
            database_type,
            "orders",
            [("orders", "customer_ref", "customers", "customer_ref")],
            conditions,
            grouped=("customers", "segment"),
            figures=[("sum", ("orders", "amount")), ("count", None)],
            at_least=3,
            top=5,
        )
        tree = sql.parse(text, database_type)
        assert sql.not_read_only(tree) is None and sql.count_floors(tree) == {3}
        tables = {"orders": ["channel", "status", "amount", "customer_ref"], "customers": ["segment", "customer_ref"]}
        assert sql.conditions(sql.Reading(tree, tables)) == set(conditions)
        assert "'O''Neil'" in text and " orders" not in text.lower().replace('"orders"', "").replace("`orders`", "")


def test_proposing_with_a_connection_asks_the_designer_only_about_outlines_the_trial_kept(
    sales_paths: tuple[Path, Path], trying: Trying
) -> None:
    """Each outline the designer is shown passed the trial; those dropped are recorded with why and shown to no
    model. Proposing without a connection says its outlines were not tried."""
    asked: list[str] = []

    class Designer(ScriptedLLM):
        def generate(self, system: str, prompt: str, schema: type) -> Intent:  # type: ignore[override]
            asked.append(prompt)
            return Intent(title="A task", intent="What a person would want to know.", would_anyone_ask=True)

    with GraphStore.open(sales_paths[1]) as store:
        result = propose(store, Designer([]), OutlineOptions(count=6), trying=trying)
        shown = [designer_prompt(p.outline, store.notes(p.outline.tables)) for p in result.proposals]
        untried = propose(store, Designer([]), OutlineOptions(count=2))
    assert result.tried and result.dropped and len(result.proposals) == 6
    assert all(reason.startswith("Tried against the database:") for _, reason in result.dropped)
    # The designer was asked about the proposals and nothing else, each once.
    assert asked[: len(shown)] == shown
    for p in result.proposals:
        assert try_outline(p.outline, trying).outline == p.outline
    assert not untried.tried and not untried.dropped
