"""Check 6: every filter in the reference SQL changes the result.

Proves nothing in the SQL is decoration, and that each condition can be tested
for. Each condition of a WHERE or HAVING is removed in turn and the query run
again: if the result is the same without it, the condition does nothing on this
data, and a solver that leaves it out could not be told apart from one that
keeps it. So is each value of a list of values (`IN`, `NOT IN`): a value whose
removal changes nothing is decoration too (VAL-6, docs/product/R17.md).

Joins are judged differently, because taking a join out of a query usually
leaves SQL that cannot run: a table that is joined must be read by something
other than its own join condition, or must link two other tables. A table
joined and never used is decoration.
"""

from __future__ import annotations

from graph_task_factory.engine import sql
from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.compare import same_result
from graph_task_factory.engine.errors import ConnectorError, SqlError

NAME = "every_clause_matters"
# The most conditions, and values of lists, checked one by one. A task a person would ask has a handful; each
# costs a query.
MAX_CONDITIONS = 40


def check(draft: Draft, context: Context) -> CheckResult:
    scope = context.scope
    try:
        tree = sql.parse(draft.sql, scope.database_type)
    except SqlError as e:
        return CheckResult(name=NAME, passed=False, detail=str(e))

    reading = sql.Reading(tree, scope.tables)
    used_beyond_join = {c.table for c in reading.columns if not c.join_only}
    known = {t.lower(): t for t in scope.tables}
    read = {known[t.lower()] for t in sql.tables_used(tree) if t.lower() in known}
    # A table that links two others is needed though nothing else is read from
    # it: it is how the other two meet.
    partners: dict[str, set[str]] = {}
    for j in reading.joins:
        partners.setdefault(j.left[0], set()).add(j.right[0])
        partners.setdefault(j.right[0], set()).add(j.left[0])
    links = {t for t, others in partners.items() if len(others) >= 2}
    # The table a query selects FROM is what its rows are rows of: a COUNT(*)
    # over it reads it without naming a column.
    counted = {known[t.lower()] for t in sql.from_tables(tree) if t.lower() in known}
    idle = sorted(read - used_beyond_join - links - counted) if len(read) > 1 else []
    if idle:
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"{', '.join(idle)} is joined but nothing is read from it. Remove the join or use the table.",
            data={"unused_tables": idle},
        )

    clauses = sql.removable_clauses(tree, scope.database_type)
    if len(clauses) > MAX_CONDITIONS:
        # Each condition is a query of its own, and the statement is made again for each: past this, the
        # check is not carried out, and a check that is not carried out fails.
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The SQL has {len(clauses)} conditions joined by AND and values of lists in them; at most "
            f"{MAX_CONDITIONS} are checked one by one. Write it with fewer.",
        )
    cap = context.limits.max_result_rows
    try:
        reference = context.result or context.connector.run(draft.sql, cap)
        context.result = reference
        for clause in clauses:
            try:
                without = context.connector.run(clause.without, cap)
            except ConnectorError:
                # The query cannot run without the condition, so it is needed.
                continue
            # A result too large to compare is different from the reference,
            # which fits: the condition narrowed it.
            if not without.truncated and same_result(reference, without):
                return CheckResult(
                    name=NAME,
                    passed=False,
                    detail=f"Removing {clause.said()} does not change the result, so it does nothing here. "
                    "Remove it, or choose one that matters.",
                    data={
                        "idle_condition": clause.of or clause.text,
                        **({"idle_value": clause.text} if clause.of else {}),
                    },
                )
    except ConnectorError as e:
        return CheckResult(name=NAME, passed=False, detail=f"The query did not run: {e}")
    n = len(clauses)
    detail = (
        f"Removing any one of {n} condition{'s' if n != 1 else ''} changes the result." if n else "No filter to remove."
    )
    return CheckResult(name=NAME, passed=True, detail=detail, data={"conditions": n, "tables": sorted(read)})
