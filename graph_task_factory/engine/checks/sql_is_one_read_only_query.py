"""Check 1: the reference SQL is exactly one read-only statement.

Proves the task cannot change anything. Decided by parsing the SQL, before any
of it is sent to the database.
"""

from __future__ import annotations

from graph_task_factory.engine import sql
from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.errors import SqlError

NAME = "sql_is_one_read_only_query"


def check(draft: Draft, context: Context) -> CheckResult:
    try:
        tree = sql.parse(draft.sql, context.scope.database_type)
    except SqlError as e:
        return CheckResult(name=NAME, passed=False, detail=str(e))
    reason = sql.not_read_only(tree)
    if reason:
        return CheckResult(name=NAME, passed=False, detail=f"The SQL is not a single read-only query: {reason}.")
    return CheckResult(name=NAME, passed=True, detail="A single SELECT; nothing that writes.")
