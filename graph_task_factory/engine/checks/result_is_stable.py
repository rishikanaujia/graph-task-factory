"""Check 4: the reference SQL returns the same result every time.

Proves the expected result can be compared against. Two parts:

- by reading the SQL: no function whose value changes between runs (the clock,
  a random number), and no LIMIT without an ORDER BY, which keeps whichever
  rows the database happens to produce first;
- by running it again: the result is the same under the comparison rule.

Running a query three times on a quiet database will usually agree even when
the SQL is unstable, which is why the SQL is read as well.
"""

from __future__ import annotations

from graph_task_factory.engine import sql
from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.compare import difference, same_result
from graph_task_factory.engine.errors import ConnectorError, SqlError

NAME = "result_is_stable"


def check(draft: Draft, context: Context) -> CheckResult:
    try:
        tree = sql.parse(draft.sql, context.scope.database_type)
    except SqlError as e:
        return CheckResult(name=NAME, passed=False, detail=str(e))
    unstable = sql.unstable_functions(tree)
    if unstable:
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The SQL uses {', '.join(unstable)}, whose value changes from one run to the next.",
            data={"unstable_functions": unstable},
        )
    if sql.limit_without_order(tree):
        return CheckResult(
            name=NAME,
            passed=False,
            detail="The SQL keeps a number of rows with LIMIT but no ORDER BY, so which rows it keeps is not fixed.",
        )

    runs = context.limits.stable_runs
    try:
        first = context.result or context.connector.run(draft.sql, context.limits.max_result_rows)
        context.result = first
        for attempt in range(2, runs + 1):
            again = context.connector.run(draft.sql, context.limits.max_result_rows)
            if not same_result(first, again):
                return CheckResult(
                    name=NAME,
                    passed=False,
                    detail=f"Run {attempt} returned a different result: {difference(first, again)}.",
                    data={"runs": attempt},
                )
    except ConnectorError as e:
        return CheckResult(name=NAME, passed=False, detail=f"The query did not run: {e}")
    return CheckResult(name=NAME, passed=True, detail=f"Identical across {runs} runs.", data={"runs": runs})
