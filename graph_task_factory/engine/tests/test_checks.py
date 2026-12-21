"""The hard checks. Each has a task that passes it and a task broken in exactly that way that fails it."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from graph_task_factory.engine import checks, sql
from graph_task_factory.engine.checks import (
    HARD_CHECKS,
    Context,
    Draft,
    Limits,
    every_clause_matters,
    joins_are_sound,
    question_has_no_solution,
    result_is_meaningful,
    result_is_stable,
    solvers_agree,
    sql_follows_the_outline,
    sql_is_one_read_only_query,
    sql_uses_only_the_scope,
)
from graph_task_factory.engine.compare import difference, same_answer, same_result
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import LLMError, SqlError
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm import KeyedLLM, ScriptedLLM
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, QueryResult
from graph_task_factory.engine.solvers import Solved
from graph_task_factory.engine.stages.outline import (
    Facets,
    FilterKind,
    Outline,
    OutlineFilter,
    OutlineJoin,
    OutlineReturn,
    Shape,
)
from graph_task_factory.engine.stages.validate import passed, scope_from_store, validate

QUESTION = "For orders placed on the web by enterprise customers, what is the total amount for each region?"
GOOD_SQL = (
    "SELECT r.region_name, SUM(o.amount) AS total FROM orders o "
    "JOIN customers c ON c.customer_ref = o.customer_ref JOIN regions r ON r.region_cd = c.region_cd "
    "WHERE o.channel = 'Web' AND c.segment = 'ENT' GROUP BY r.region_name"
)
GOOD = Draft(question=QUESTION, sql=GOOD_SQL)

OUTLINE = Outline(
    shape=Shape.AGGREGATE,
    root="orders",
    tables=("orders", "customers", "regions"),
    joins=(
        OutlineJoin(
            from_table="orders",
            from_column="customer_ref",
            to_table="customers",
            to_column="customer_ref",
            origin="inferred",
            confidence=1.0,
        ),
        OutlineJoin(
            from_table="customers",
            from_column="region_cd",
            to_table="regions",
            to_column="region_cd",
            origin="inferred",
            confidence=1.0,
        ),
    ),
    filters=(
        OutlineFilter(table="orders", column="channel", value="Web", rows=150, homes=1, spelling="words"),
        OutlineFilter(table="customers", column="segment", value="ENT", rows=20, homes=1, spelling="code"),
    ),
    returns=OutlineReturn(columns=(("regions", "region_name"),), function="sum", measure=("orders", "amount")),
    facets=Facets(joins=2, value_ambiguity=1, code_spelling=True, shape=Shape.AGGREGATE, difficulty="hard"),
    signature="test",
)


@pytest.fixture
def context(sales_paths: tuple[Path, Path]) -> Iterator[Context]:
    db, store_path = sales_paths
    with GraphStore.open(store_path) as store:
        scope = scope_from_store(store)
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector:
        # A solver that, asked the reference question, writes the reference SQL.
        solver = KeyedLLM({QUESTION: Solved(sql=GOOD_SQL)}, default=Solved(sql="SELECT 'no idea' AS answer"))
        yield Context(connector=connector, scope=scope, outline=OUTLINE, solver=solver, solver_schema="(tables)")


def with_sql(text: str, question: str = QUESTION) -> Draft:
    return Draft(question=question, sql=text)


def test_a_valid_task_passes_every_check(context: Context) -> None:
    """The reference task: every hard check runs, in order, and passes; its result is kept for the package."""
    results = validate(GOOD, context)
    assert [r.name for r in results] == [name for name, _ in HARD_CHECKS]
    assert all(r.passed for r in results), [r.detail for r in results if not r.passed]
    assert passed(results)
    # Web orders from enterprise customers all fall in one region in this data.
    assert context.result is not None and context.result.rows == (("North", 1700.0),)


def test_the_checks_are_fixed_in_code_and_stop_at_the_first_failure(context: Context) -> None:
    """Nine checks, a tuple no setting changes; a failure ends validation and is not a pass."""
    assert isinstance(HARD_CHECKS, tuple) and len(HARD_CHECKS) == 9
    assert HARD_CHECKS[-1][0] == "solvers_agree"
    results = validate(with_sql("DELETE FROM orders"), context)
    assert [r.name for r in results] == ["sql_is_one_read_only_query"]
    assert not passed(results)
    assert not passed(validate(GOOD, context)[:-1])


# ---------------------------------------------------------------- 1


@pytest.mark.parametrize(
    "text",
    [
        "DELETE FROM orders",
        "UPDATE orders SET amount = 0",
        "INSERT INTO lonely VALUES ('x', 'y')",
        "DROP TABLE lonely",
        "SELECT 1; SELECT 2",
        "WITH gone AS (DELETE FROM orders RETURNING *) SELECT * FROM gone",
        "",
        "SELEC region_name FRM regions",
    ],
)
def test_anything_but_one_read_only_query_fails_check_1(context: Context, text: str) -> None:
    """A write, two statements, a write hidden in a CTE, nothing at all, or unreadable SQL."""
    assert not sql_is_one_read_only_query.check(with_sql(text), context).passed


def test_a_select_a_union_and_a_cte_pass_check_1(context: Context) -> None:
    """Reads in their usual forms are accepted."""
    for text in (GOOD_SQL, "SELECT 1 UNION SELECT 2", "WITH x AS (SELECT 1 AS n) SELECT n FROM x", GOOD_SQL + ";"):
        assert sql_is_one_read_only_query.check(with_sql(text), context).passed


# ---------------------------------------------------------------- 5 (the question)


@pytest.mark.parametrize(
    "question",
    [
        "What is the total by region_cd?",
        "Sum the amount per customer_ref for web orders",
        "SELECT region_name FROM regions for web orders",
        "Totals where channel = 'Web', group by region",
        "",
    ],
)
def test_a_question_that_gives_the_solution_away_fails(context: Context, question: str) -> None:
    """A column identifier, SQL, or no question at all."""
    assert not question_has_no_solution.check(with_sql(GOOD_SQL, question), context).passed


def test_a_question_in_plain_words_passes_though_it_says_customers_and_orders(context: Context) -> None:
    """Table names that are ordinary words are how a person asks; they give nothing away."""
    result = question_has_no_solution.check(GOOD, context)
    assert result.passed
    assert "customers" in QUESTION and "orders" in QUESTION


# ---------------------------------------------------------------- 2


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("SELECT * FROM secrets", "not in the scope"),
        ("SELECT o.nope FROM orders o", "not in the tables"),
        ("SELECT c.customer_name FROM customers c WHERE o.status = 'OPEN'", "not in the tables"),
        ("SELECT c.email FROM customers c", "personal data"),
        ("SELECT COUNT(*) FROM customers c WHERE c.email = 'c1@example.com'", "personal data"),
        ("SELECT region_name FROM regions WHERE no_such_function(region_cd) = 1", "could not plan"),
    ],
)
def test_sql_outside_the_scope_fails_check_2(context: Context, text: str, said: str) -> None:
    """A table or column that is not there, a column marked as personal data, or SQL the database cannot plan."""
    result = sql_uses_only_the_scope.check(with_sql(text), context)
    assert not result.passed and said in result.detail


@pytest.mark.parametrize(
    "text",
    [
        "SELECT * FROM customers",
        "SELECT * FROM customers WHERE segment = 'ENT'",
        "SELECT c.* FROM customers c",
        "SELECT customers.* FROM customers",
        "SELECT x.email FROM (SELECT * FROM customers) x",
        "WITH x AS (SELECT * FROM customers) SELECT email FROM x",
        "SELECT x.* FROM (SELECT c.* FROM customers c) x",
        "SELECT * FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref",
        "SELECT o.order_ref, c.* FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref",
    ],
)
def test_a_star_reads_every_column_it_stands_for_and_cannot_bring_out_one_that_is_off_limits(
    context: Context, text: str
) -> None:
    """`*` names no column, and returns the one marked as personal data all the same: alone, for one table,
    inside a subquery or a WITH whose columns are then used, or beside a join. Each is refused, naming the
    column, before anything is sent to the database."""
    before = context.connector.queries_sent
    result = sql_uses_only_the_scope.check(with_sql(text), context)
    assert not result.passed and "personal data: customers.email" in result.detail
    assert context.connector.queries_sent == before


@pytest.mark.parametrize(
    "text",
    [
        "SELECT COUNT(*) FROM customers",
        "SELECT segment, COUNT(*) FROM customers GROUP BY segment",
        "SELECT * FROM regions",
        "SELECT r.* FROM regions r",
        "SELECT o.* FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref",
    ],
)
def test_counting_rows_and_a_star_over_tables_with_nothing_off_limits_are_still_allowed(
    context: Context, text: str
) -> None:
    """`COUNT(*)` reads no column. A star over a table none of whose columns is off limits reads nothing it
    may not, also when a table that has one is joined to it."""
    result = sql_uses_only_the_scope.check(with_sql(text), context)
    assert result.passed, result.detail


def test_a_result_name_used_in_order_by_is_not_mistaken_for_a_column(context: Context) -> None:
    """`ORDER BY total` refers to what the SELECT named, not to a column of a table."""
    text = "SELECT channel, COUNT(*) AS total FROM orders GROUP BY channel ORDER BY total DESC, channel"
    assert sql_uses_only_the_scope.check(with_sql(text), context).passed


def test_table_and_column_names_are_matched_without_regard_to_case(context: Context) -> None:
    """A database that ignores case in names is not failed for it."""
    assert sql_uses_only_the_scope.check(with_sql("SELECT REGION_NAME FROM Regions"), context).passed


# ---------------------------------------------------------------- the outline


def test_sql_that_reads_other_tables_than_the_outline_fails(context: Context) -> None:
    """Dropping the regions table, or adding one, makes it a different task from the one that was drawn."""
    fewer = "SELECT c.region_cd, SUM(o.amount) FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref WHERE o.channel = 'Web' AND c.segment = 'ENT' GROUP BY c.region_cd"  # noqa: E501
    result = sql_follows_the_outline.check(with_sql(fewer), context)
    assert not result.passed and "does not read regions" in result.detail
    more = GOOD_SQL.replace("FROM orders o", "FROM orders o JOIN lonely l ON l.kind = o.channel")
    assert "reads lonely" in sql_follows_the_outline.check(with_sql(more), context).detail


@pytest.mark.parametrize(
    "changed",
    [GOOD_SQL.replace("c.segment = 'ENT'", "c.segment = 'SMB'"), GOOD_SQL.replace(" AND c.segment = 'ENT'", "")],
)
def test_sql_that_changes_or_drops_an_outline_filter_fails(context: Context, changed: str) -> None:
    """Another value, or no filter at all, where the outline has one."""
    result = sql_follows_the_outline.check(with_sql(changed), context)
    assert not result.passed and "customers.segment = 'ENT'" in result.detail


# The valid task's outline with a list of channels and an order status left out (docs/product/R17.md).
KINDS_OUTLINE = OUTLINE.model_copy(
    update={
        "filters": (
            OutlineFilter(
                table="orders",
                column="channel",
                value="Web",
                rows=300,
                homes=1,
                spelling="words",
                kind=FilterKind.ONE_OF,
                others=("Phone",),
            ),
            OutlineFilter(
                table="orders", column="status", value="OPEN", rows=200, homes=1, spelling="code", kind=FilterKind.NOT
            ),
            OutlineFilter(table="customers", column="segment", value="ENT", rows=20, homes=1, spelling="code"),
        )
    }
)
KINDS_SQL = GOOD_SQL.replace("o.channel = 'Web'", "o.channel IN ('Web', 'Phone') AND o.status <> 'OPEN'")


@pytest.mark.parametrize(
    "written",
    [
        KINDS_SQL,
        KINDS_SQL.replace("o.status <> 'OPEN'", "NOT o.status = 'OPEN'"),
        KINDS_SQL.replace("o.status <> 'OPEN'", "o.status NOT IN ('OPEN')"),
        KINDS_SQL.replace("o.status <> 'OPEN'", "o.status != 'OPEN'"),
        KINDS_SQL.replace("IN ('Web', 'Phone')", "IN ('Phone', 'Web')"),
    ],
)
def test_sql_that_applies_a_list_and_a_value_left_out_as_drawn_passes_check_9(context: Context, written: str) -> None:
    """A list is an IN holding exactly its values, in any order; a value left out may be written three ways."""
    context.outline = KINDS_OUTLINE
    assert sql_follows_the_outline.check(with_sql(written), context).passed


@pytest.mark.parametrize(
    ("written", "said"),
    [
        (
            KINDS_SQL.replace("IN ('Web', 'Phone')", "IN ('Web', 'Phone', 'Store')"),
            "orders.channel IN ('Web', 'Phone')",
        ),
        (KINDS_SQL.replace("IN ('Web', 'Phone')", "= 'Web'"), "orders.channel IN ('Web', 'Phone')"),
        (
            KINDS_SQL.replace("o.channel IN ('Web', 'Phone')", "(o.channel = 'Web' OR o.channel = 'Phone')"),
            "orders.channel IN ('Web', 'Phone')",
        ),
        (KINDS_SQL.replace("o.status <> 'OPEN'", "o.status = 'OPEN'"), "orders.status <> 'OPEN'"),
        (KINDS_SQL.replace(" AND o.status <> 'OPEN'", ""), "orders.status <> 'OPEN'"),
    ],
)
def test_sql_that_writes_a_list_or_a_value_left_out_another_way_fails_check_9(
    context: Context, written: str, said: str
) -> None:
    """Another list, one value for a list, a list written with OR (whose values check 6 cannot take out one by one),
    a value kept where the outline leaves it out, or the exclusion dropped: each is another task."""
    context.outline = KINDS_OUTLINE
    result = sql_follows_the_outline.check(with_sql(written), context)
    assert not result.passed and said in result.detail


FLOOR_OUTLINE = OUTLINE.model_copy(update={"returns": OUTLINE.returns.model_copy(update={"at_least": 5})})


@pytest.mark.parametrize(
    "having",
    [
        "HAVING COUNT(*) >= 5",
        "HAVING 5 <= COUNT(*)",
        "HAVING COUNT(*) > 4",
        "HAVING SUM(o.amount) > 0 AND COUNT(*) >= 5",
    ],
)
def test_sql_that_keeps_the_groups_the_outline_keeps_passes_check_9(context: Context, having: str) -> None:
    """A floor on the count of a group's rows, written either way round, or as more than one less."""
    context.outline = FLOOR_OUTLINE
    assert sql_follows_the_outline.check(with_sql(f"{GOOD_SQL} {having}"), context).passed


@pytest.mark.parametrize(
    "having", ["", "HAVING COUNT(*) >= 6", "HAVING COUNT(o.amount) >= 5", "HAVING SUM(o.amount) >= 5"]
)
def test_sql_that_drops_or_changes_the_outlines_floor_fails_check_9(context: Context, having: str) -> None:
    """No floor, another floor, or a floor on something other than the count of rows: another task."""
    context.outline = FLOOR_OUTLINE
    result = sql_follows_the_outline.check(with_sql(f"{GOOD_SQL} {having}".strip()), context)
    assert not result.passed and "HAVING COUNT(*) >= 5" in result.detail
    assert result.data == {"missing_floor": 5}


def test_a_task_with_no_outline_has_nothing_to_follow(context: Context) -> None:
    """A task edited by a person or read back from a package passes this check."""
    context.outline = None
    assert sql_follows_the_outline.check(with_sql("SELECT region_name FROM regions"), context).passed


# ---------------------------------------------------------------- 7 (joins)


def test_a_join_the_graph_does_not_trust_fails(context: Context) -> None:
    """Two columns equated that the graph has no join for."""
    text = "SELECT o.order_ref FROM orders o JOIN customers c ON c.segment = o.channel"
    result = joins_are_sound.check(with_sql(text), context)
    assert not result.passed and "no trusted join" in result.detail


def test_a_total_over_repeated_rows_fails_and_a_distinct_total_passes(context: Context) -> None:
    """Counting customers after joining their orders counts each customer once per order."""
    join = "FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref"
    inflated = joins_are_sound.check(with_sql(f"SELECT COUNT(c.customer_ref) {join}"), context)
    assert not inflated.passed and "counts them more than once" in inflated.detail
    assert joins_are_sound.check(with_sql(f"SELECT COUNT(DISTINCT c.customer_ref) {join}"), context).passed
    assert joins_are_sound.check(with_sql(f"SELECT MAX(c.customer_name) {join}"), context).passed
    assert joins_are_sound.check(with_sql(f"SELECT SUM(o.amount) {join}"), context).passed


def test_a_list_a_join_repeats_fails_and_one_that_names_each_row_once_passes(context: Context) -> None:
    """Listing customers through their orders gives each customer once per order: the result repeats rows, which
    the solvers' comparison would forgive. DISTINCT, or a column of the orders themselves, lists each once."""
    join = "FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref"
    repeated = joins_are_sound.check(with_sql(f"SELECT c.customer_name {join}"), context)
    assert not repeated.passed
    assert "lists rows of customers, which a join repeats once for each matching row of orders" in repeated.detail
    assert "SELECT DISTINCT" in repeated.detail
    assert repeated.data["repeated_list"] == ["customers"] and repeated.data["repeated_rows"] > 0
    assert joins_are_sound.check(with_sql(f"SELECT DISTINCT c.customer_name {join}"), context).passed
    assert joins_are_sound.check(with_sql(f"SELECT o.order_ref, c.customer_name {join}"), context).passed
    assert joins_are_sound.check(with_sql(f"SELECT c.customer_name {join} GROUP BY c.customer_name"), context).passed


def test_a_list_that_could_repeat_but_does_not_passes(context: Context) -> None:
    """Execution decides: a list of the repeated side whose result holds no row twice (one order matched) passes."""
    sql_text = (
        "SELECT c.customer_name FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref "
        "WHERE o.order_ref = (SELECT MIN(order_ref) FROM orders)"
    )
    assert joins_are_sound.check(with_sql(sql_text), context).passed


def test_a_list_whose_query_cannot_run_fails_closed(context: Context) -> None:
    """Whether a list repeats its rows is seen by running it; a query that does not run fails the check."""
    sql_text = (
        "SELECT c.customer_name FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref LIMIT -1 OFFSET 'x'"
    )
    result = joins_are_sound.check(with_sql(sql_text), context)
    assert not result.passed and "did not run" in result.detail


def test_a_join_written_in_the_where_clause_is_judged_too(context: Context) -> None:
    """An old-style join is still a join: trusted pairs pass, others fail."""
    good = "SELECT o.order_ref FROM orders o, customers c WHERE c.customer_ref = o.customer_ref"
    bad = "SELECT o.order_ref FROM orders o, customers c WHERE c.customer_name = o.order_ref"
    assert joins_are_sound.check(with_sql(good), context).passed
    assert not joins_are_sound.check(with_sql(bad), context).passed


# ---------------------------------------------------------------- 3


def test_a_query_with_no_rows_too_many_rows_or_an_empty_column_fails_check_3(context: Context) -> None:
    """Nothing matched; more rows than can be kept; a column with no value in any row."""
    none = result_is_meaningful.check(
        with_sql("SELECT order_ref FROM orders WHERE channel = 'Carrier pigeon'"), context
    )
    assert not none.passed and "no rows" in none.detail
    context.limits = Limits(max_result_rows=10)
    many = result_is_meaningful.check(with_sql("SELECT order_ref FROM orders"), context)
    assert not many.passed and "more than 10 rows" in many.detail
    empty = result_is_meaningful.check(with_sql("SELECT channel, NULL AS blank FROM orders GROUP BY channel"), context)
    assert not empty.passed and "'blank'" in empty.detail


def test_a_query_that_cannot_run_fails_check_3_and_is_not_an_error(context: Context) -> None:
    """A check that cannot be carried out has not passed."""
    result = result_is_meaningful.check(with_sql("SELECT * FROM table_that_is_not_there"), context)
    assert not result.passed and "did not run" in result.detail


# ---------------------------------------------------------------- 4


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("SELECT channel, RANDOM() AS r FROM orders GROUP BY channel", "changes from one run"),
        ("SELECT channel, CURRENT_TIMESTAMP AS t FROM orders GROUP BY channel", "changes from one run"),
        ("SELECT order_ref FROM orders LIMIT 5", "LIMIT but no ORDER BY"),
    ],
)
def test_sql_whose_result_is_not_fixed_fails_check_4(context: Context, text: str, said: str) -> None:
    """A random number, the clock, or a LIMIT that keeps whichever rows come first."""
    result = result_is_stable.check(with_sql(text), context)
    assert not result.passed and said in result.detail


def test_a_fixed_query_passes_check_4_after_being_run_again(context: Context) -> None:
    """Three runs, the same result each time."""
    before = context.connector.queries_sent
    result = result_is_stable.check(GOOD, context)
    assert result.passed and result.data == {"runs": 3}
    assert context.connector.queries_sent - before == 3


# ---------------------------------------------------------------- 6


def test_a_condition_that_changes_nothing_fails_check_6(context: Context) -> None:
    """Every enterprise customer's order is already delivered here, so the status condition does nothing."""
    text = GOOD_SQL.replace("o.channel = 'Web'", "o.status = 'DELIVERED'")
    result = every_clause_matters.check(with_sql(text), context)
    assert not result.passed and "o.status = 'DELIVERED'" in result.detail


def test_a_table_joined_and_never_used_fails_check_6_but_a_linking_table_passes(context: Context) -> None:
    """regions joined and nothing read from it is decoration; customers, which links orders to regions, is not."""
    join = "FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref"
    idle = f"SELECT o.channel, COUNT(*) {join} GROUP BY o.channel"
    result = every_clause_matters.check(with_sql(idle), context)
    assert not result.passed and "customers is joined but nothing is read from it" in result.detail
    linking = (
        "SELECT r.region_name, COUNT(*) FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref "
        "JOIN regions r ON r.region_cd = c.region_cd GROUP BY r.region_name"
    )
    assert every_clause_matters.check(with_sql(linking), context).passed


def test_a_value_of_a_list_that_changes_nothing_fails_check_6_and_one_whose_values_all_matter_passes(
    context: Context,
) -> None:
    """Customers in the north are all enterprise and those in the east all government, so of the two regions the
    list of segments keeps only the north: the list matters, but 'SMB' in it does nothing, and the check names the
    value. Web and phone orders both have enterprise customers: that list passes, each of its values taken out in
    turn (VAL-6)."""
    idle = (
        "SELECT o.channel, COUNT(*) AS n FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref "
        "WHERE c.segment IN ('ENT', 'SMB') AND c.region_cd IN ('NO', 'EA') GROUP BY o.channel"
    )
    result = every_clause_matters.check(with_sql(idle), context)
    assert not result.passed and "the value 'SMB' of c.segment IN ('ENT', 'SMB')" in result.detail
    assert result.data["idle_value"] == "'SMB'"
    assert result.data["idle_condition"] == "c.segment IN ('ENT', 'SMB')"
    both = every_clause_matters.check(with_sql(KINDS_SQL), context)
    assert both.passed and both.data["conditions"] == 5


def test_every_condition_of_the_valid_task_matters(context: Context) -> None:
    """Both filters change the result when removed; one extra query each."""
    result = every_clause_matters.check(GOOD, context)
    assert result.passed and result.data["conditions"] == 2


# ---------------------------------------------------------------- reading SQL


def test_each_condition_can_be_removed_leaving_runnable_sql() -> None:
    """Conditions of WHERE and HAVING are offered one at a time; a join written in the WHERE is not."""
    text = "SELECT a.x, COUNT(*) FROM a, b WHERE a.k = b.k AND a.y = 'p' AND b.z > 3 GROUP BY a.x HAVING COUNT(*) > 1"
    clauses = sql.removable_clauses(sql.parse(text, DatabaseType.SQLITE), DatabaseType.SQLITE)
    assert [c.text for c in clauses] == ["a.y = 'p'", "b.z > 3", "COUNT(*) > 1"]
    assert "a.y" not in clauses[0].without and "a.k = b.k" in clauses[0].without and "b.z > 3" in clauses[0].without
    assert "HAVING" not in clauses[2].without


def test_each_value_of_a_list_can_be_removed_alone() -> None:
    """A list of two or more literal values, IN or NOT IN, offers each value too, after the condition itself; a list
    of one value, or one that is a subquery, offers only the condition."""
    text = "SELECT x FROM a WHERE a.y IN ('p', 'q') AND a.z NOT IN ('r', 's') AND a.w IN ('t') AND a.v IN (SELECT 1)"
    clauses = sql.removable_clauses(sql.parse(text, DatabaseType.SQLITE), DatabaseType.SQLITE)
    said = [c.said() for c in clauses]
    assert said == [
        "the condition a.y IN ('p', 'q')",
        "the value 'p' of a.y IN ('p', 'q')",
        "the value 'q' of a.y IN ('p', 'q')",
        "the condition NOT a.z IN ('r', 's')",
        "the value 'r' of NOT a.z IN ('r', 's')",
        "the value 's' of NOT a.z IN ('r', 's')",
        "the condition a.w IN ('t')",
        "the condition a.v IN (SELECT 1)",
    ]
    assert "a.y IN ('q')" in clauses[1].without and "a.z NOT IN ('r', 's')" not in clauses[1].without
    assert "NOT a.z IN ('r')" in clauses[5].without


def test_conditions_are_read_with_their_kind() -> None:
    """Each comparison of a column with literal values, as `=`, `<>`, `in` or `not in`; `NOT x = 'v'` is `<>`, and
    a comparison with no literal, a subquery or a column is not one."""
    text = (
        "SELECT 1 FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref WHERE o.status IN ('OPEN', 'X') "
        "AND NOT (o.channel = 'Web') AND c.segment <> 'GOV' AND o.channel NOT IN ('Phone') AND o.amount = 5 "
        "AND o.order_ref IN (SELECT order_ref FROM orders)"
    )
    tables = {"orders": ["status", "channel", "amount", "order_ref", "customer_ref"], "customers": ["segment"]}
    found = sql.conditions(sql.Reading(sql.parse(text, DatabaseType.SQLITE), tables))
    assert found == {
        sql.Condition("orders", "status", "in", frozenset({"OPEN", "X"})),
        sql.Condition("orders", "channel", "<>", frozenset({"Web"})),
        sql.Condition("customers", "segment", "<>", frozenset({"GOV"})),
        sql.Condition("orders", "channel", "not in", frozenset({"Phone"})),
        sql.Condition("orders", "amount", "=", frozenset({"5"})),
    }


def test_the_least_count_a_having_keeps_groups_by_is_read() -> None:
    """`COUNT(*) >= n` either way round, `COUNT(*) > m` as m + 1; a count of a column, a fraction or a floor in a
    WHERE is not one."""
    text = (
        "SELECT a, COUNT(*) FROM t WHERE b > 3 GROUP BY a "
        "HAVING 3 <= COUNT(*) AND COUNT(*) > 4 AND COUNT(x) >= 9 AND COUNT(*) >= 2.5"
    )
    assert sql.count_floors(sql.parse(text, DatabaseType.SQLITE)) == {3, 5}


def test_unreadable_sql_is_an_error_the_checks_turn_into_a_failure() -> None:
    """Nothing, two statements, or text that is not SQL."""
    for text in ("", "   ;  ", "SELECT 1; SELECT 2", "SELECT FROM WHERE"):
        with pytest.raises(SqlError):
            sql.parse(text, DatabaseType.MYSQL)


# ---------------------------------------------------------------- comparing results


def result(rows: list[tuple], columns: tuple[str, ...] = ("a", "b"), truncated: bool = False) -> QueryResult:
    return QueryResult(columns=columns, rows=tuple(rows), truncated=truncated)


def test_results_are_the_same_whatever_the_row_order_and_column_names() -> None:
    """Rows in another order and columns under other names are the same result."""
    a = result([("West", 10), ("East", 20)])
    b = result([("East", 20), ("West", 10)], columns=("region", "total"))
    assert same_result(a, b) and difference(a, b) == ""


def test_numbers_are_equal_across_types_and_tiny_differences() -> None:
    """A whole number, the same decimal, a Decimal, and 0.1 + 0.2 against 0.3."""
    assert same_result(result([("x", 3)]), result([("x", 3.0)]))
    assert same_result(result([("x", Decimal("3.50"))]), result([("x", 3.5)]))
    assert same_result(result([("x", 0.1 + 0.2)]), result([("x", 0.3)]))
    assert not same_result(result([("x", 3.01)]), result([("x", 3.02)]))


def test_text_is_compared_exactly_and_missing_equals_only_missing() -> None:
    """Case and spaces count; a missing value is not zero or empty text."""
    assert not same_result(result([("West", 1)]), result([("WEST", 1)]))
    assert not same_result(result([("West ", 1)]), result([("West", 1)]))
    assert same_result(result([(None, 1)]), result([(None, 1)]))
    assert not same_result(result([(None, 1)]), result([("", 1)]))
    assert not same_result(result([(None, 1)]), result([(0, 1)]))


def test_a_repeated_row_counts_as_many_times_as_it_occurs() -> None:
    """Two results with the same distinct rows but different repeats are different."""
    assert not same_result(result([("x", 1), ("x", 1), ("y", 2)]), result([("x", 1), ("y", 2), ("y", 2)]))


def test_different_shapes_and_cut_off_results_are_never_the_same() -> None:
    """Another number of rows or columns, or a result cut off at the limit."""
    a = result([("x", 1)])
    assert difference(a, result([("x", 1), ("y", 2)])) == "1 rows against 2"
    assert difference(a, result([("x",)], columns=("a",))) == "2 columns against 1"
    assert not same_result(a, result([("x", 1)], truncated=True))
    assert "differ" in difference(a, result([("x", 2)]))
    assert checks.HARD_CHECKS


# ---------------------------------------------------------------- 8 (solver agreement)

OTHER_SQL = "SELECT r.region_name, COUNT(*) AS n FROM orders o JOIN customers c ON c.customer_ref = o.customer_ref JOIN regions r ON r.region_cd = c.region_cd GROUP BY r.region_name"  # noqa: E501
THIRD_SQL = "SELECT channel, COUNT(*) AS n FROM orders GROUP BY channel"


def agreement(context: Context, solver_sql: list[str | Exception]) -> checks.CheckResult:
    """Run the agreement check with a solver that writes the given SQL, one per run."""
    context.solver = ScriptedLLM(
        [s if isinstance(s, Exception) else Solved(sql=s) for s in solver_sql], model="solver-m"
    )
    context.result = context.connector.run(GOOD_SQL, 500)
    context.solver_shown = {"kind": "schema with values", "tables": ["customers", "orders", "regions"]}
    return solvers_agree.check(GOOD, context)


def test_solvers_that_reach_the_reference_result_agree(context: Context) -> None:
    """Three runs, three results equal to the reference: agreed, with every run kept as evidence."""
    result = agreement(context, [GOOD_SQL, GOOD_SQL, GOOD_SQL])
    assert result.passed and result.data["outcome"] == "agreed" and result.data["matched"] == 3
    runs = result.data["runs"]
    assert [r["outcome"] for r in runs] == ["matches"] * 3
    assert all(r["model"] == "solver-m" and r["sql"] == GOOD_SQL for r in runs)
    assert result.data["shown"]["tables"] == ["customers", "orders", "regions"]
    # The solver was given the question and the tables, never the reference SQL.
    assert all(QUESTION in c.prompt and GOOD_SQL not in c.prompt for c in context.solver.calls)


def test_two_of_three_is_enough_and_one_of_three_is_not(context: Context) -> None:
    """Two matching runs agree; one matching run leaves the task unsolved."""
    two = agreement(context, [GOOD_SQL, THIRD_SQL, GOOD_SQL])
    assert two.passed and two.data["matched"] == 2
    one = agreement(context, [GOOD_SQL, THIRD_SQL, "SELECT COUNT(*) AS n FROM lonely"])
    assert not one.passed and one.data["outcome"] == "unsolved" and "Only 1 of 3" in one.detail


def test_two_runs_agreeing_on_another_result_make_the_task_ambiguous(context: Context) -> None:
    """The question was read another way twice: rejected as ambiguous, even with one run matching."""
    result = agreement(context, [OTHER_SQL, GOOD_SQL, OTHER_SQL])
    assert not result.passed and result.data["outcome"] == "ambiguous"
    assert "can be read another way" in result.detail


def test_runs_that_differ_from_the_reference_and_from_each_other_are_unsolved_not_ambiguous(context: Context) -> None:
    """Three different wrong results show no second reading, only that the solver did not get there."""
    result = agreement(context, [OTHER_SQL, THIRD_SQL, "SELECT COUNT(*) AS n FROM lonely"])
    assert not result.passed and result.data["outcome"] == "unsolved"


def test_a_solver_answer_in_other_columns_or_with_repeated_rows_still_matches(context: Context) -> None:
    """Columns in another order with an extra one, and rows repeated: the same answer, recorded as a looser match."""
    reordered = GOOD_SQL.replace(
        "SELECT r.region_name, SUM(o.amount) AS total", "SELECT SUM(o.amount) AS t, 'x' AS extra, r.region_name"
    )
    repeated = f"{GOOD_SQL} UNION ALL {GOOD_SQL}"
    result = agreement(context, [reordered, repeated, GOOD_SQL])
    assert result.passed and result.data["matched"] == 3
    assert [r["outcome"] for r in result.data["runs"]] == [
        "matches (other columns or repeated rows)",
        "matches (other columns or repeated rows)",
        "matches",
    ]


def test_a_solver_that_writes_a_write_is_refused_and_its_sql_is_never_run(context: Context) -> None:
    """A solver's SQL is a model's SQL: one that is not a read is not sent to the database."""
    before = context.connector.queries_sent
    result = agreement(context, ["DELETE FROM orders", "DROP TABLE regions", "SELECT 1; SELECT 2"])
    assert not result.passed
    assert [r["outcome"].split(":")[0] for r in result.data["runs"]] == ["refused", "refused", "unreadable SQL"]
    # One query: the reference SQL run by the test's own helper. None of the solver's.
    assert context.connector.queries_sent - before == 1
    assert context.connector.count_rows("orders") == 600


def test_a_solver_that_gives_no_answer_or_bad_sql_counts_as_a_run_that_did_not_match(context: Context) -> None:
    """A model error and SQL the database refuses are recorded and do not stop the other runs."""
    result = agreement(context, [LLMError("no answer that fits Solved"), "SELECT nope FROM orders", GOOD_SQL])
    assert not result.passed and result.data["matched"] == 1
    outcomes = [r["outcome"] for r in result.data["runs"]]
    assert outcomes[0].startswith("no answer") and outcomes[1].startswith("refused") and outcomes[2] == "matches"


def test_with_no_solver_the_check_fails_and_cannot_be_skipped(context: Context) -> None:
    """A check that cannot be carried out has not passed."""
    context.solver = None
    context.result = context.connector.run(GOOD_SQL, 500)
    assert not solvers_agree.check(GOOD, context).passed
    context.solver, context.result = ScriptedLLM([]), None
    assert not solvers_agree.check(GOOD, context).passed


def test_how_many_runs_and_how_many_must_agree_are_limits(context: Context) -> None:
    """With five runs and four needed, three matching is not enough."""
    context.limits = Limits(solver_runs=5, solvers_required=4)
    result = agreement(context, [GOOD_SQL, GOOD_SQL, GOOD_SQL, THIRD_SQL, "SELECT COUNT(*) AS n FROM lonely"])
    assert not result.passed and result.data["matched"] == 3 and len(result.data["runs"]) == 5


# ---------------------------------------------------------------- the looser comparison


def test_the_same_answer_allows_other_column_order_extra_columns_and_repeats_only() -> None:
    """Exact when equal; loose for reordered or extra columns and repeated rows; nothing else."""
    reference = result([("West", 10), ("East", 20)])
    assert same_answer(reference, result([("East", 20), ("West", 10)])) == "exact"
    assert same_answer(reference, result([(10, "West"), (20, "East")])) == "loose"
    assert same_answer(reference, result([(1, "West", 10), (2, "East", 20)], columns=("id", "a", "b"))) == "loose"
    assert same_answer(reference, result([("West", 10), ("West", 10), ("East", 20)])) == "loose"
    assert same_answer(reference, result([("West", 10), ("East", 21)])) == ""
    assert same_answer(reference, result([("West", 10)])) == ""
    assert same_answer(reference, result([("West", 10), ("East", 20), ("North", 5)])) == ""
    assert same_answer(reference, result([("West",), ("East",)], columns=("a",))) == ""
    assert same_answer(reference, result([("West", 10), ("East", 20)], truncated=True)) == ""
