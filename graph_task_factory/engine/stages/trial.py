"""Trying an outline against the database before a model is asked about it (docs/product/R17.md, section 6).

Most outlines the checks refuse are refused for what the outline is, not for
what an author wrote: its query returns no rows, or one of its filters keeps
the same rows as the others. The graph cannot see either, and each such outline
costs the designer's and the author's calls before the checks refuse it.

So code writes the query the outline stands for (`sql.outline_query`) and puts
it through checks 1, 2, 3 and 6 as they are: one read-only statement, within
the scope, with a result worth asking for, and no condition or value of a list
that changes nothing. An outline that fails is dropped with the check's
sentence. An outline that keeps groups by their count has its floor set here,
from the groups' counts after its filters.

This is not a check, and it accepts nothing. A task is decided only by the nine
checks on the author's SQL, and its expected result is the output of the SQL
that is packaged. The query written here is never shown to a model, stored or
packaged, and its rows are held only while it runs. A query that cannot be run
drops the outline: an outline is never kept untried.
"""

from __future__ import annotations

from dataclasses import dataclass

from graph_task_factory.engine import sql
from graph_task_factory.engine.checks import (
    every_clause_matters,
    result_is_meaningful,
    sql_is_one_read_only_query,
    sql_uses_only_the_scope,
)
from graph_task_factory.engine.checks.base import Context, Draft, Limits, Scope
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import ConnectorError, SqlError
from graph_task_factory.engine.stages.outline import FilterKind, Outline, OutlineFilter, Shape, count_floor

# The checks an outline's own query is put through, in the order validation runs them. Check 5 needs a question,
# 9 and 7 are true of code's query by how it is written, 4 and 8 are about the author's SQL and question.
_TRIED = (sql_is_one_read_only_query, sql_uses_only_the_scope, result_is_meaningful, every_clause_matters)


@dataclass(frozen=True)
class Trying:
    """What trying outlines needs: the read-only connection, and what a task may use."""

    connector: Connector
    scope: Scope
    limits: Limits = Limits()


@dataclass(frozen=True)
class Tried:
    """The outline to keep, its floor set from the database; or None, and why it was dropped."""

    outline: Outline | None
    reason: str = ""


def _condition(f: OutlineFilter) -> sql.Condition:
    if f.kind is FilterKind.ONE_OF:
        return sql.Condition(f.table, f.column, "in", frozenset(f.compared))
    op = "<>" if f.kind is FilterKind.NOT else "="
    return sql.Condition(f.table, f.column, op, frozenset((f.value,)))


def query_for(outline: Outline, trying: Trying, counting: bool = False) -> str:
    """The query the outline stands for. Counting, the count of each group's rows, with no floor."""
    r = outline.returns
    joins = [(j.from_table, j.from_column, j.to_table, j.to_column) for j in outline.joins]
    conditions = [_condition(f) for f in outline.filters]
    database_type = trying.scope.database_type
    if outline.shape in (Shape.FILTER, Shape.JOIN):
        return sql.outline_query(
            database_type, outline.root, joins, conditions, listed=r.columns, distinct=outline.each_once
        )
    if counting:
        return sql.outline_query(
            database_type, outline.root, joins, conditions, grouped=r.columns[0], figures=[("count", None)]
        )
    figures = [(r.function or "count", r.measure)]
    if r.second is not None:
        figures.append((r.second.function, r.second.measure))
    return sql.outline_query(
        database_type,
        outline.root,
        joins,
        conditions,
        grouped=r.columns[0],
        figures=figures,
        at_least=r.at_least,
        top=r.limit,
    )


def try_outline(outline: Outline, trying: Trying) -> Tried:
    """Run the outline's own query and keep the outline only if checks 1, 2, 3 and 6 pass it."""
    try:
        if outline.returns.at_least is not None:
            floor = _floor_after_filters(outline, trying)
            if floor is None:
                return Tried(None, "Tried against the database: no floor on the groups' counts leaves a group out.")
            outline = outline.model_copy(update={"returns": outline.returns.model_copy(update={"at_least": floor})})
        query = query_for(outline, trying)
    except (ConnectorError, SqlError) as e:
        return Tried(None, f"Tried against the database: the query did not run: {e}")
    context = Context(connector=trying.connector, scope=trying.scope, limits=trying.limits)
    draft = Draft(question="", sql=query)
    for check in _TRIED:
        result = check.check(draft, context)
        if not result.passed:
            return Tried(None, f"Tried against the database: {result.detail}")
    return Tried(outline)


def _floor_after_filters(outline: Outline, trying: Trying) -> int | None:
    """The median of the groups' counts that the outline's query finds, with its filters and no floor."""
    counted = trying.connector.run(query_for(outline, trying, counting=True), trying.limits.max_result_rows)
    if counted.truncated:
        return None
    return count_floor([(str(group), int(n)) for group, n in counted.rows])
