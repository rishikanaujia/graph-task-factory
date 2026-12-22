"""Drawing task outlines from the graph, and turning them into proposals."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from graph_task_factory.engine import cli
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm import ScriptedLLM
from graph_task_factory.engine.stages import outline as O
from graph_task_factory.engine.stages.outline import OutlineOptions, Shape, draw_outlines
from graph_task_factory.engine.stages.propose import DESIGNER_SYSTEM, Intent, propose


@pytest.fixture
def sales_store(sales_paths: tuple[Path, Path]) -> Path:
    """The graph store of the shared sales database (see conftest)."""
    return sales_paths[1]


def _draw(path: Path, **options: object) -> O.DrawResult:
    with GraphStore.open(path) as store:
        return draw_outlines(store, OutlineOptions(**options))  # type: ignore[arg-type]


def test_the_same_seed_draws_the_same_outlines_and_another_seed_draws_others(sales_store: Path) -> None:
    """Drawing is reproducible: nothing but the store, the options and the seed decides it."""
    first, again, other = _draw(sales_store, seed=3), _draw(sales_store, seed=3), _draw(sales_store, seed=4)
    assert [o.signature for o in first.outlines] == [o.signature for o in again.outlines]
    assert first.outlines == again.outlines
    assert [o.describe() for o in first.outlines] != [o.describe() for o in other.outlines]


def test_no_two_outlines_share_a_signature(sales_store: Path) -> None:
    """Asked for more than the small graph holds: every outline differs, and repeats are counted. With up to three
    filters of four kinds the small graph holds about 175 different outlines."""
    result = _draw(sales_store, count=300)
    signatures = [o.signature for o in result.outlines]
    assert len(signatures) == len(set(signatures))
    assert result.duplicates > 0 and len(result.outlines) < 300


def test_the_shapes_come_in_an_even_mix(sales_store: Path) -> None:
    """Twelve outlines over four shapes: three of each, or near it. The shape behind is drawn next, but every
    fourth attempt takes the shapes in turn, so that a shape that cannot be drawn does not block the others."""
    result = _draw(sales_store, count=12)
    counts = {shape: sum(1 for o in result.outlines if o.shape is shape) for shape in Shape}
    assert sum(counts.values()) == 12 and min(counts.values()) >= 2 and max(counts.values()) <= 4


def test_only_the_shapes_asked_for_are_drawn(sales_store: Path) -> None:
    """With only rankings wanted, only rankings come back, each keeping its top groups."""
    result = _draw(sales_store, count=4, shapes=(Shape.RANKING,))
    assert result.outlines and all(o.shape is Shape.RANKING and o.returns.limit == 5 for o in result.outlines)


def test_joins_lead_from_the_many_side_and_only_trusted_ones_are_used(sales_store: Path) -> None:
    """Every join in an outline is in the graph at 0.8 or more, and is walked from the side that repeats."""
    with GraphStore.open(sales_store) as store:
        trusted = {
            (j["from_table"], j["from_column"], j["to_table"], j["to_column"])
            for j in store.joins(min_confidence=0.8)
            if j["cardinality"] != "many_to_many"
        }
    result = _draw(sales_store, count=30)
    used = {(j.from_table, j.from_column, j.to_table, j.to_column) for o in result.outlines for j in o.joins}
    assert used and used <= trusted
    assert ("orders", "customer_ref", "customers", "customer_ref") in used
    assert not any(j.to_table == "orders" for o in result.outlines for j in o.joins)


def test_every_joined_table_is_needed_by_the_outline(sales_store: Path) -> None:
    """A table is joined only if a filter or a returned column is in it, or it is on the way to one."""
    for o in _draw(sales_store, count=30).outlines:
        needed = {o.root} | {f.table for f in o.filters} | {t for t, _ in o.returns.columns}
        for j in reversed(o.joins):
            assert j.to_table in needed
            needed.add(j.from_table)
        assert set(o.tables) == needed


def test_a_join_outline_always_has_a_join_and_a_filter_outline_never_does(sales_store: Path) -> None:
    """The shape says what the task is: a join crosses tables, a filter stays in one."""
    result = _draw(sales_store, count=24)
    assert all(o.joins for o in result.outlines if o.shape is Shape.JOIN)
    assert all(not o.joins and len(o.tables) == 1 and o.filters for o in result.outlines if o.shape is Shape.FILTER)


def test_a_filter_keeps_some_rows_and_leaves_some_out(sales_store: Path) -> None:
    """Each filter is on stored values, exactly as stored, each holding at least five rows, and together not
    nearly all. A list's rows are its values' together; its homes, the most columns any of them is in."""
    with GraphStore.open(sales_store) as store:
        rows = {t["name"]: t["rows"] for t in store.snapshot_tables()}
        for o in draw_outlines(store, OutlineOptions(count=60)).outlines:
            for f in o.filters:
                # A filter on a lookup's meaning is drawn from the code it stands for, in the coded column.
                table, column = f.through if f.lookup == "meaning" and f.through else (f.table, f.column)
                compared = (f.means,) if f.lookup == "meaning" else f.compared
                stored = dict(store.values_of(table, column))
                assert all(v in stored and stored[v] >= 5 for v in compared)
                assert f.rows == sum(stored[v] for v in compared) <= 0.9 * rows[table]
                assert f.homes == max(len(store.find_value(v)) for v in f.compared)


def test_personal_data_is_never_filtered_on_listed_or_grouped_by(sales_store: Path) -> None:
    """The email column is marked as personal data and appears in no outline."""
    for o in _draw(sales_store, count=40).outlines:
        columns = {(f.table, f.column) for f in o.filters} | set(o.returns.columns)
        assert ("customers", "email") not in columns
        assert "email" not in o.describe()


def test_a_number_that_labels_is_not_measured(sales_store: Path) -> None:
    """Totals, averages, minimums and maximums are taken of the amount, on the table the outline is about; never
    of a code."""
    measured = {o.returns.measure for o in _draw(sales_store, count=40).outlines if o.returns.measure}
    assert measured == {("orders", "amount")}
    for o in _draw(sales_store, count=40).outlines:
        if o.returns.measure:
            assert o.returns.measure[0] == o.root and o.returns.function in O.AGGREGATES
        if o.returns.second and o.returns.second.measure:
            assert o.returns.second.measure == ("orders", "amount")


def test_a_table_with_no_joins_still_gets_single_table_outlines(sales_store: Path) -> None:
    """`lonely` joins nothing: it appears alone, and never in a join outline."""
    outlines = [o for o in _draw(sales_store, count=40).outlines if "lonely" in o.tables]
    assert outlines and all(o.tables == ("lonely",) and o.shape is not Shape.JOIN for o in outlines)


def test_outlines_spread_over_the_tables(sales_store: Path) -> None:
    """Eight outlines over four tables that can start one: every table is used."""
    result = _draw(sales_store, count=8)
    assert result.tables_available == 4 and result.tables_used == 4


def test_signatures_already_taken_are_skipped(sales_store: Path) -> None:
    """A run that carries on from an earlier one draws none of the earlier outlines again."""
    first = _draw(sales_store, count=6)
    taken = frozenset(o.signature for o in first.outlines)
    with GraphStore.open(sales_store) as store:
        later = draw_outlines(store, OutlineOptions(count=6), skip=taken)
    assert later.outlines and not ({o.signature for o in later.outlines} & taken)


def test_with_no_joins_allowed_every_outline_is_one_table(sales_store: Path) -> None:
    """max_joins 0: no outline joins, and join outlines cannot be drawn at all."""
    result = _draw(sales_store, count=12, max_joins=0)
    assert result.outlines and all(not o.joins for o in result.outlines)
    assert not any(o.shape is Shape.JOIN for o in result.outlines)


@pytest.mark.parametrize(
    ("value", "kind"),
    [("ENT", "code"), ("2012SU", "code"), ("W", "code"), ("32", "code"), ("A-1", "code"), ("West", "words"),
     ("Mathematics", "words"), ("STATA CENTER", "words"), ("Harvard Cross-Enrollment Prog", "words")],
)  # fmt: skip
def test_a_stored_value_is_a_code_or_words(value: str, kind: str) -> None:
    """Short, unbroken, capitals or digits is a code; anything a person would say as written is words."""
    assert O.spelling(value) == kind


def test_difficulty_counts_joins_ambiguity_and_codes() -> None:
    """One point per join, one for a value in more than three columns, one for a code."""
    assert O.difficulty(0, 1, False) == "easy" and O.difficulty(1, 3, False) == "easy"
    assert O.difficulty(1, 4, False) == "medium" and O.difficulty(0, 9, True) == "medium"
    assert O.difficulty(2, 4, False) == "hard" and O.difficulty(1, 4, True) == "hard"


def test_facets_are_read_from_the_outline(sales_store: Path) -> None:
    """Facets give the joins, the most ambiguous value, whether a code is filtered on, and the shape."""
    for o in _draw(sales_store, count=30).outlines:
        f = o.facets
        assert f.joins == len(o.joins) and f.shape is o.shape
        assert f.value_ambiguity == max((x.homes for x in o.filters), default=0)
        assert f.code_spelling == any(x.spelling == "code" for x in o.filters)
        assert f.filters == len(o.filters)
        assert f.lists_or_exclusions == sum(1 for x in o.filters if x.kind in (O.FilterKind.ONE_OF, O.FilterKind.NOT))
        assert f.second_measure == (o.returns.second is not None) and f.keeps_groups == (o.returns.at_least is not None)
        assert f.difficulty == O.difficulty(
            f.joins,
            f.value_ambiguity,
            f.code_spelling,
            f.filters,
            f.lists_or_exclusions,
            f.second_measure,
            f.keeps_groups,
            f.lookup,
        )
        assert f.lookup == any(x.lookup for x in o.filters)


def test_every_kind_of_filter_is_drawn_each_on_a_column_of_its_own(sales_store: Path) -> None:
    """Plain filters, lists of values, values left out and flags are all drawn; an outline has at most three
    filters, never two on one column, and never a value left out as its only or first filter."""
    outlines = _draw(sales_store, count=60).outlines
    kinds = {f.kind for o in outlines for f in o.filters}
    assert kinds == set(O.FilterKind)
    assert any(len(o.filters) > 1 for o in outlines)
    for o in outlines:
        assert len(o.filters) <= 3
        assert len({(f.table, f.column) for f in o.filters}) == len(o.filters)
        assert not o.filters or o.filters[0].kind is not O.FilterKind.NOT


def test_no_filter_is_drawn_that_another_already_decides(sales_store: Path) -> None:
    """A customer's region code decides which region a customer meets, so no outline filters on it and on the
    regions table too; and no two filters are on columns the graph links by shared values, directly or through
    another column, since they say the same thing twice or contradict each other (docs/product/R17.md). Without the
    first half of the rule this graph draws such an outline; on it, every linked pair is also caught by the first
    half, so the second is held by the test below."""
    with GraphStore.open(sales_store) as store:
        linked = {
            frozenset({(j["from_table"], j["from_column"]), (j["to_table"], j["to_column"])}) for j in store.joins()
        }
    outlines = _draw(sales_store, count=120).outlines
    assert any(len(o.filters) > 1 for o in outlines)
    for o in outlines:
        columns = [(f.table, f.column) for f in o.filters]
        assert not any(frozenset({a, b}) in linked for a in columns for b in columns if a != b)
        for j in o.joins:
            if (j.from_table, j.from_column) in columns:
                assert not any(table == j.to_table for table, _ in columns), o.describe()


def test_columns_linked_through_a_third_are_one_family(sales_store: Path) -> None:
    """Two columns that each share values with a third hold the same kind of value, though no join links them."""
    with GraphStore.open(sales_store) as store:
        graph = O._Graph(store, OutlineOptions())
    graph._link(("a", "x"), ("hub", "k"))
    graph._link(("b", "y"), ("hub", "k"))
    assert graph.same_family(("a", "x"), ("b", "y"))
    assert not graph.same_family(("a", "x"), ("a", "x")) and not graph.same_family(("a", "x"), ("c", "z"))
    assert graph.same_family(("customers", "region_cd"), ("regions", "region_cd"))


def test_a_list_holds_two_or_three_values_of_its_column(sales_store: Path) -> None:
    """A list of values is two or three different stored values of one column, said in the outline as an IN."""
    lists = [f for o in _draw(sales_store, count=60).outlines for f in o.filters if f.kind is O.FilterKind.ONE_OF]
    assert lists
    for f in lists:
        assert 2 <= len(f.compared) <= 3 and len(set(f.compared)) == len(f.compared)
        assert f"{f.table}.{f.column} IN (" in f.describe()


def test_a_flag_is_a_column_with_two_values_and_asks_about_the_rarer(sales_store: Path) -> None:
    """`lonely.kind` holds only A and B, fifteen rows each: it is a flag, filtered on one side, with the other named,
    and the outline asks that the question say what it means rather than the stored value."""
    flags = [f for o in _draw(sales_store, count=60).outlines for f in o.filters if f.kind is O.FilterKind.FLAG]
    assert flags and all((f.table, f.column) == ("lonely", "kind") for f in flags)
    assert all(f.value == "A" and f.others == ("B",) and f.compared == ("A",) for f in flags)
    assert "never the stored value" in flags[0].describe()


def test_only_as_many_filters_as_asked_for_are_drawn(sales_store: Path) -> None:
    """With max_filters 1, every outline has one filter or none, and none leaves a value out."""
    outlines = _draw(sales_store, count=40, max_filters=1).outlines
    assert all(len(o.filters) <= 1 for o in outlines)
    assert not any(f.kind is O.FilterKind.NOT for o in outlines for f in o.filters)


def test_a_list_or_a_value_left_out_is_not_a_duplicate_of_a_plain_filter() -> None:
    """The signature names a list or an exclusion with its column, so it differs from `=` on that column. A plain
    filter and a flag are named by the column alone, as every filter was before there were kinds, so an earlier
    proposal keeps its signature."""

    def on(kind: O.FilterKind) -> O.OutlineFilter:
        return O.OutlineFilter(
            table="orders", column="status", value="OPEN", rows=5, homes=1, spelling="code", kind=kind, others=("X",)
        )

    signed = {k: O.signature(Shape.FILTER, ("orders",), (), (on(k),)) for k in O.FilterKind}
    assert signed[O.FilterKind.EQUALS] == signed[O.FilterKind.FLAG]
    assert len({signed[O.FilterKind.EQUALS], signed[O.FilterKind.ONE_OF], signed[O.FilterKind.NOT]}) == 3
    before = O.OutlineFilter(table="orders", column="status", value="OPEN", rows=5, homes=1, spelling="code")
    assert O.signature(Shape.FILTER, ("orders",), (), (before,)) == signed[O.FilterKind.EQUALS]


def test_an_outline_stored_before_there_were_kinds_reads_as_it_was() -> None:
    """A proposal stored before this slice has filters with no kind and facets with no count of filters: it reads
    back as plain filters, and is described as it was (GEN-15)."""
    stored = {
        "table": "orders",
        "column": "status",
        "value": "OPEN",
        "rows": 200,
        "homes": 1,
        "spelling": "code",
    }
    f = O.OutlineFilter.model_validate(stored)
    assert f.kind is O.FilterKind.EQUALS and f.compared == ("OPEN",)
    assert f.describe() == "Filter orders.status = 'OPEN' (200 rows)."
    facets = O.Facets.model_validate(
        {"joins": 0, "value_ambiguity": 1, "code_spelling": True, "shape": "filter", "difficulty": "easy"}
    )
    assert facets.filters == 0 and facets.lists_or_exclusions == 0


def test_difficulty_counts_extra_filters_and_lists_or_exclusions() -> None:
    """One point for each filter past the first and one for each list or value left out; one plain filter adds
    nothing, so an outline's difficulty from before is unchanged."""
    assert O.difficulty(0, 1, False, 1, 0) == O.difficulty(0, 1, False) == "easy"
    assert O.difficulty(0, 1, False, 2, 0) == "easy" and O.difficulty(0, 1, False, 2, 1) == "medium"
    assert O.difficulty(1, 1, False, 3, 1) == "hard"


def test_aggregates_take_a_minimum_a_maximum_and_a_second_figure_on_the_root(sales_store: Path) -> None:
    """Every function is drawn; a second figure is another function or another measure than the first, and both
    are taken on the root, whose rows no join repeats (docs/product/R17.md)."""
    outlines = _draw(sales_store, count=200, shapes=(Shape.AGGREGATE, Shape.RANKING)).outlines
    assert {o.returns.function for o in outlines} == {"count", *O.AGGREGATES}
    seconds = [o for o in outlines if o.returns.second is not None]
    assert seconds and all(o.facets.second_measure for o in seconds)
    for o in seconds:
        first, second = (o.returns.function, o.returns.measure), (o.returns.second.function, o.returns.second.measure)
        assert first != second
        assert all(m is None or m[0] == o.root for _, m in (first, second))
        assert ", with the " in o.describe() or ", with a count of rows," in o.describe()
    assert not _draw(sales_store, count=60, second_measure_share=0.0).outlines[0].returns.second


def test_groups_are_kept_by_the_median_count_only_with_no_filter_and_grouped_on_the_root(tmp_path: Path) -> None:
    """The floor is the median of the rows each value of the group column has in the graph, and is drawn only on
    the root's own column and with no filter, where those are the groups' counts; it always leaves a group out.
    Drawn from the shipped sample, whose groups differ in size: in the tests' sales database every group of a
    column is the same size, and no floor can leave one out."""
    store_path = tmp_path / "shop.store"
    shutil.copytree(Path(__file__).resolve().parents[3] / "examples" / "shop.store", store_path)
    outlines = _draw(store_path, count=200, shapes=(Shape.AGGREGATE, Shape.RANKING), keep_groups_share=1.0).outlines
    kept = [o for o in outlines if o.returns.at_least is not None]
    assert kept and all(o.facets.keeps_groups for o in kept)
    with GraphStore.open(store_path) as store:
        for o in kept:
            table, column = o.returns.columns[0]
            assert table == o.root
            counts = sorted(n for _, n in store.values_of(table, column))
            assert o.returns.at_least == counts[(len(counts) - 1) // 2] > counts[0]
            assert not o.filters and o.tables == (o.root,)
            assert f"HAVING COUNT(*) >= {o.returns.at_least}" in o.describe()
    assert all(o.returns.columns[0][0] == o.root for o in kept)
    assert not any(o.returns.at_least for o in _draw(store_path, count=60, keep_groups_share=0.0).outlines)


def test_a_floor_is_the_median_and_none_where_it_would_keep_every_group() -> None:
    """The lower median, so the floor is a count a value has; none for one value, a floor of one row, or a floor
    every group reaches."""
    assert O.count_floor([("a", 9), ("b", 4), ("c", 2), ("d", 1)]) == 2
    assert O.count_floor([("a", 9), ("b", 4), ("c", 2)]) == 4
    assert O.count_floor([("a", 9)]) is None and O.count_floor([("a", 1), ("b", 1), ("c", 5)]) is None
    assert O.count_floor([("a", 200), ("b", 200), ("c", 200)]) is None


def test_keeping_groups_by_count_is_in_the_signature_and_an_outline_without_keeps_its_own() -> None:
    """A floor makes another task; with none, the signature is what it was before this slice, so a stored
    proposal or task still matches its own."""
    filters = (O.OutlineFilter(table="t", column="c", value="v", rows=5, homes=1, spelling="words"),)
    plain = O.signature(Shape.AGGREGATE, ("t",), (), filters)
    assert O.signature(Shape.AGGREGATE, ("t",), (), filters, keeps_groups=False) == plain
    assert O.signature(Shape.AGGREGATE, ("t",), (), filters, keeps_groups=True) != plain


def test_returns_stored_before_there_were_two_figures_or_floors_read_as_they_were() -> None:
    """A proposal stored before reads with no second figure and no floor, and is described as it was (GEN-15)."""
    r = O.OutlineReturn.model_validate(
        {"columns": [["orders", "channel"]], "function": "sum", "measure": ["orders", "amount"], "limit": None}
    )
    assert r.second is None and r.at_least is None
    facets = O.Facets.model_validate(
        {"joins": 0, "value_ambiguity": 1, "code_spelling": True, "shape": "aggregate", "difficulty": "easy"}
    )
    assert not facets.second_measure and not facets.keeps_groups


def test_difficulty_counts_a_second_figure_and_a_floor() -> None:
    """One point each; without them the difficulty is what it was."""
    assert O.difficulty(1, 1, False, 1, 0, False, False) == O.difficulty(1, 1, False) == "easy"
    assert O.difficulty(1, 1, False, 1, 0, True, False) == "medium"
    assert O.difficulty(1, 1, False, 1, 0, True, True) == "hard"


# ---------------------------------------------------------------- the designer


def intent(title: str = "A title", ask: bool = True, reason: str = "") -> Intent:
    return Intent(title=title, intent="What a person would want to know.", would_anyone_ask=ask, reason=reason)


def test_the_designer_words_each_outline_and_cannot_change_it(sales_store: Path) -> None:
    """Three proposals: each is an outline drawn by code with the designer's title and intent."""
    llm = ScriptedLLM([intent("One"), intent("Two"), intent("Three")], provider="scripted", model="designer-model")
    with GraphStore.open(sales_store) as store:
        expected = draw_outlines(store, OutlineOptions(count=6)).outlines[:3]
        result = propose(store, llm, OutlineOptions(count=3))
    assert [p.title for p in result.proposals] == ["One", "Two", "Three"]
    assert [p.outline for p in result.proposals] == expected
    assert (result.provider, result.model) == ("scripted", "designer-model")
    assert all(c.system == DESIGNER_SYSTEM and c.schema is Intent for c in llm.calls)
    assert llm.calls[0].prompt == f"Outline: {expected[0].describe()}"
    assert llm.remaining == 0


def test_an_outline_the_designer_refuses_is_dropped_and_replaced(sales_store: Path) -> None:
    """The second outline is refused with a reason: it is recorded, and the next outline takes its place."""
    llm = ScriptedLLM([intent("One"), intent(ask=False, reason="nobody groups by a load flag"), intent("Three")])
    with GraphStore.open(sales_store) as store:
        result = propose(store, llm, OutlineOptions(count=2))
    assert [p.title for p in result.proposals] == ["One", "Three"]
    ((refused, reason),) = result.refused
    assert reason == "nobody groups by a load flag"
    assert refused.signature not in {p.outline.signature for p in result.proposals}


def test_an_outline_with_no_usable_answer_is_recorded_and_the_rest_go_on(sales_store: Path) -> None:
    """One failed call does not stop proposing; it is reported with its error."""
    llm = ScriptedLLM([LLMError("no answer that fits Intent"), intent("Two"), intent("Three")])
    with GraphStore.open(sales_store) as store:
        result = propose(store, llm, OutlineOptions(count=2))
    assert [p.title for p in result.proposals] == ["Two", "Three"]
    assert len(result.failed) == 1 and "no answer that fits" in result.failed[0][1]
    assert not result.stopped


def test_a_designer_that_keeps_failing_stops_proposing(sales_store: Path) -> None:
    """Three failures in a row: the model is unusable, and it is not asked about every remaining outline."""
    llm = ScriptedLLM([LLMError("The model gateway refused the key")] * 10)
    with GraphStore.open(sales_store) as store:
        result = propose(store, llm, OutlineOptions(count=5))
    assert result.proposals == [] and len(result.failed) == 3 and len(llm.calls) == 3
    assert "failed 3 times in a row" in result.stopped and "refused the key" in result.stopped


def test_the_designer_is_asked_no_more_than_needed(sales_store: Path) -> None:
    """With two proposals wanted and both accepted, two calls are made although more outlines were drawn."""
    llm = ScriptedLLM([intent(), intent(), intent(), intent()])
    with GraphStore.open(sales_store) as store:
        result = propose(store, llm, OutlineOptions(count=2))
    assert len(result.proposals) == 2 and len(llm.calls) == 2 and len(result.drawn.outlines) >= 2


# ---------------------------------------------------------------- the propose command


def test_propose_without_the_designer_prints_outlines_and_needs_no_model(
    sales_store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--no-designer draws and prints, with each outline's difficulty and what makes it hard."""
    assert cli.main(["propose", "--store", str(sales_store), "--count", "4", "--no-designer"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "  1. [" in out and "  4. [" in out and "Shape: " in out
    assert "4 of 4 wanted." in out and "Tables used: " in out


def test_propose_given_a_connection_tries_each_outline_and_says_which_it_dropped(
    sales_paths: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """With a connection, each outline is tried against the database and those dropped are listed with why;
    without one, the output says the outlines were not tried; half a connection is refused (docs/product/R17.md)."""
    db, store = sales_paths
    given = ["propose", "--store", str(store), "--count", "6", "--no-designer", "--type", "sqlite"]
    assert cli.main([*given, "--database", str(db)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "6 of 6 wanted." in out and "Each outline was tried against the database first;" in out
    assert "  Tried against the database: " in out
    assert cli.main(["propose", "--store", str(store), "--count", "2", "--no-designer"]) == cli.EXIT_OK
    assert "The outlines were not tried against the database." in capsys.readouterr().out
    assert cli.main(given) == cli.EXIT_USAGE
    assert "give both --type and --database" in capsys.readouterr().err


def test_propose_with_the_designer_prints_each_intent_and_names_the_model(
    sales_store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With a model, each proposal shows its title and intent; a refusal shows its reason."""
    monkeypatch.chdir(tmp_path)
    llm = ScriptedLLM([intent("Sales by region"), intent(ask=False, reason="means nothing"), intent("Late orders")])
    monkeypatch.setattr(cli, "client_for", lambda chosen, settings: llm)
    assert cli.main(["propose", "--store", str(sales_store), "--count", "2", "--shapes", "aggregate,ranking"]) == 0
    out = capsys.readouterr().out
    assert "Sales by region: What a person would want to know." in out and "Late orders:" in out
    assert "refused by the designer: means nothing" in out
    assert "2 of 2 wanted." in out and "refused: 1" in out and "Designer: scripted scripted." in out


def test_propose_fails_when_the_designer_cannot_be_used_and_refuses_an_unknown_shape(
    sales_store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A model that keeps failing ends the command with exit 1; a misspelt shape is a usage error."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        cli, "client_for", lambda chosen, settings: ScriptedLLM([LLMError("Ollama could not be reached")] * 5)
    )
    assert cli.main(["propose", "--store", str(sales_store), "--count", "3"]) == cli.EXIT_FAILED
    assert "Stopped early" in capsys.readouterr().err
    assert cli.main(["propose", "--store", str(sales_store), "--shapes", "pivot", "--no-designer"]) == cli.EXIT_USAGE
    assert "Shapes are: filter, join, aggregate, ranking" in capsys.readouterr().err


def test_a_list_of_joined_tables_asks_for_each_value_once() -> None:
    """A list that returns only columns of tables the root joins to would give each of their rows once per row of
    the root: the outline asks for each once. A list with a column of the root, or a total, does not."""
    join = O.OutlineJoin(
        from_table="orders",
        from_column="customer_ref",
        to_table="customers",
        to_column="customer_ref",
        origin="declared",
        confidence=1.0,
    )
    facets = O.Facets(joins=1, value_ambiguity=1, code_spelling=False, shape=Shape.JOIN, difficulty="easy")

    def outline(columns: tuple[tuple[str, str], ...], shape: Shape = Shape.JOIN) -> O.Outline:
        returns = O.OutlineReturn(columns=columns, function="count" if shape is Shape.AGGREGATE else None)
        return O.Outline(
            shape=shape,
            root="orders",
            tables=("orders", "customers"),
            joins=(join,),
            filters=(),
            returns=returns,
            facets=facets,
            signature="s",
        )

    joined = outline((("customers", "customer_name"),))
    assert joined.each_once
    assert "List each once (SELECT DISTINCT): a join repeats them once for each row of orders." in joined.describe()
    with_root = outline((("customers", "customer_name"), ("orders", "order_ref")))
    assert not with_root.each_once and "List each once" not in with_root.describe()
    assert not outline((("customers", "segment"),), Shape.AGGREGATE).each_once
