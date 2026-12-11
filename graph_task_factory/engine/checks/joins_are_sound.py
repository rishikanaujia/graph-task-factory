"""Check 7: the joins are ones the graph accepts, and no total is inflated.

Proves the SQL does not answer a different question by accident. Two parts:

- every pair of columns the SQL equates across two tables is a join the graph
  trusts: declared by the database, confirmed by a person, or inferred strongly
  enough. A join the graph does not know is refused: it may be right, but
  nothing vouches for it;
- no SUM, AVG or COUNT is taken over rows that a join repeats. Joining a table
  to one that holds several rows per key repeats the first table's rows, and a
  total over them counts each several times. MIN, MAX and totals of DISTINCT
  values are not changed by repeats and are allowed;
- no list repeats a row because of a join (docs/product/R13.md). A list with no
  DISTINCT that returns only columns of tables a join repeats gives each of
  their rows once for every matching row of the table it joins, which is not
  what "which stores..." asks. Whether it does is decided by running it: such a
  list whose result holds a row more than once is refused. One that returns a
  column of a table that is not repeated, or whose result repeats nothing,
  passes. The solvers' comparison forgives repeated rows, so without this a
  repeated list would be accepted as the expected result.

A join whose columns come through a CTE or subquery cannot be tied to tables
here and is not judged; it is counted in the result's data.
"""

from __future__ import annotations

from graph_task_factory.engine import sql
from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.compare import normalise
from graph_task_factory.engine.errors import ConnectorError, SqlError

NAME = "joins_are_sound"


def check(draft: Draft, context: Context) -> CheckResult:
    scope = context.scope
    try:
        tree = sql.parse(draft.sql, scope.database_type)
    except SqlError as e:
        return CheckResult(name=NAME, passed=False, detail=str(e))
    reading = sql.Reading(tree, scope.tables)

    unknown, repeated, no_unique_side = [], set(), False
    # For each repeated table, the tables whose matching rows repeat it.
    repeated_by: dict[str, set[str]] = {}
    for used in reading.joins:
        trusted = scope.join_between(used.left, used.right)
        if trusted is None:
            unknown.append(f"{used.left[0]}.{used.left[1]} = {used.right[0]}.{used.right[1]}")
            continue
        if trusted.has_unique_side:
            # The unique side's rows are repeated once for each matching row of the many side.
            repeated.add(trusted.one[0])
            repeated_by.setdefault(trusted.one[0], set()).add(trusted.many[0])
        else:
            no_unique_side = True
            repeated.update((trusted.many[0], trusted.one[0]))
            repeated_by.setdefault(trusted.one[0], set()).add(trusted.many[0])
            repeated_by.setdefault(trusted.many[0], set()).add(trusted.one[0])
    if unknown:
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The graph has no trusted join for {'; '.join(sorted(set(unknown))[:4])}. "
            "Join only on the columns given.",
            data={"unknown_joins": sorted(set(unknown))},
        )

    inflated = sorted(
        {t.text for t in sql.totals(reading, scope.database_type) if not t.distinct and t.tables & repeated}
    )
    if inflated:
        why = "a join with no unique side repeats rows on both sides" if no_unique_side else "a join repeats its rows"
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"{', '.join(inflated[:4])} is taken over a table whose rows are repeated ({why}), so it counts "
            "them more than once. Total the table the question is about, or total it before joining.",
            data={"inflated_totals": inflated, "repeated_tables": sorted(repeated)},
        )
    listed = sql.listed_tables(reading)
    if listed and listed <= repeated:
        found = _repeated_list(draft, context, listed, repeated_by)
        if found is not None:
            return found
    n = len(reading.joins)
    detail = f"{n} join{'s' if n != 1 else ''}, all trusted; no total is inflated." if n else "No joins."
    return CheckResult(name=NAME, passed=True, detail=detail, data={"joins": n})


def _repeated_list(
    draft: Draft, context: Context, listed: frozenset[str], repeated_by: dict[str, set[str]]
) -> CheckResult | None:
    """Run a list that a join could repeat, and refuse it if its result holds a row more than once."""
    try:
        result = context.connector.run(draft.sql, context.limits.max_result_rows)
    except ConnectorError as e:
        # Fail closed: whether the list repeats its rows could not be seen.
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The query did not run, so whether a join repeats its rows is not known: {e}",
        )
    seen: set[tuple[object, ...]] = set()
    twice = 0
    for row in result.rows:
        # Rows are told apart as the comparison rule tells values apart.
        key = tuple(normalise(v) for v in row)
        if key in seen:
            twice += 1
        seen.add(key)
    if not twice:
        return None
    of = ", ".join(sorted(listed))
    by = sorted({t for table in listed for t in repeated_by.get(table, ())} - listed)
    each = ", ".join(by) or "the table it joins"
    return CheckResult(
        name=NAME,
        passed=False,
        detail=f"The query lists rows of {of}, which a join repeats once for each matching row of {each}: "
        f"{twice} row{'s' if twice != 1 else ''} of its result {'are' if twice != 1 else 'is'} a repeat. "
        f"Write SELECT DISTINCT, or return a column of {each}.",
        data={"repeated_list": sorted(listed), "repeated_by": by, "repeated_rows": twice},
    )
