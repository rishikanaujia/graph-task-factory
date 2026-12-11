"""Check 2: the reference SQL uses only the scope, and the database can plan it.

Proves the task is runnable where it was made. Three parts:

- every table is in the scope;
- every column can be tied to a table in the scope and exists there, and none
  is marked as personal data unless it only joins two tables (VAL-18);
- the database itself plans the query, which catches what parsing cannot.
"""

from __future__ import annotations

from graph_task_factory.engine import sql
from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.errors import ConnectorError, SqlError

NAME = "sql_uses_only_the_scope"


def check(draft: Draft, context: Context) -> CheckResult:
    scope = context.scope
    try:
        tree = sql.parse(draft.sql, scope.database_type)
    except SqlError as e:
        return CheckResult(name=NAME, passed=False, detail=str(e))

    beyond = sql.beyond_the_scope(tree, scope.tables, scope.personal)
    if beyond is not None:
        data = {"tables": "tables_outside_scope", "columns": "unknown_columns", "off_limits": "personal_data_columns"}
        return CheckResult(name=NAME, passed=False, detail=beyond.says(), data={data[beyond.kind]: list(beyond.names)})
    known = {t.lower(): t for t in scope.tables}

    try:
        context.connector.explain(draft.sql)
    except ConnectorError as e:
        return CheckResult(name=NAME, passed=False, detail=f"The database could not plan the query: {e}")
    tables = sorted(known[t.lower()] for t in sql.tables_used(tree))
    return CheckResult(
        name=NAME,
        passed=True,
        detail=f"{len(tables)} table{'s' if len(tables) != 1 else ''}, all in scope. The database planned it.",
        data={"tables": tables},
    )
