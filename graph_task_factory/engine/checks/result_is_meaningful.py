"""Check 3: the reference SQL returns a result worth asking for.

Proves the task has an answer: the query runs within its limits, returns at
least one row, has no column that is empty in every row, and is small enough to
be kept as an expected result.

An empty column almost always means a join or filter that matched nothing for
it, or the wrong column read: the query "works" and answers nothing.
"""

from __future__ import annotations

from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.errors import ConnectorError

NAME = "result_is_meaningful"


def check(draft: Draft, context: Context) -> CheckResult:
    cap = context.limits.max_result_rows
    try:
        result = context.connector.run(draft.sql, cap)
    except ConnectorError as e:
        return CheckResult(name=NAME, passed=False, detail=f"The query did not run: {e}")
    context.result = result
    if result.truncated:
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The query returns more than {cap} rows, too many to keep as an expected result. "
            "Narrow it or aggregate.",
            data={"row_limit": cap},
        )
    if not result.rows:
        return CheckResult(name=NAME, passed=False, detail="The query returns no rows.", data={"rows": 0})
    empty = [name for i, name in enumerate(result.columns) if all(row[i] is None for row in result.rows)]
    if empty:
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"Every row is empty in {', '.join(repr(c) for c in empty)}: a join or filter matched nothing "
            "for it, or the wrong column was read.",
            data={"rows": len(result.rows), "empty_columns": empty},
        )
    return CheckResult(
        name=NAME,
        passed=True,
        detail=f"{len(result.rows)} row{'s' if len(result.rows) != 1 else ''}, {len(result.columns)} "
        f"column{'s' if len(result.columns) != 1 else ''}, none empty.",
        data={"rows": len(result.rows), "columns": len(result.columns)},
    )
