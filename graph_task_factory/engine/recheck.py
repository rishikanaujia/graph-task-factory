"""Checking a task again: does its reference SQL still return the result it was validated with?
(docs/product/R5.md)

One step, for one package, against the database as it is now:

1. the tables it reads are compared with what the package recorded of each
   (`TablesNow`). This explains; it decides nothing;
2. its reference SQL is run and what comes back is compared with the
   recorded result, by the one rule for comparing results.

**A task is stale only when its reference SQL no longer returns its recorded
result,** or can no longer be run. A table that has changed is reported beside
a task that still answers. On a database in use every table changes; a task is
not stale for that.

**A check that could not be made is "not checked", never "stale".** When the
SQL does not run, the database is asked to plan it: if it cannot be planned
(a table or a column is gone), the task is stale; if the database itself
cannot be reached, or the query ran out of time, nothing was learned about the
task.

This is not a validation: no other check runs, and no model is asked
anything. Every query is a read. Nothing here stores anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from graph_task_factory.engine import sql
from graph_task_factory.engine.compare import same_answer
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import ConnectorError, Failure, SqlError
from graph_task_factory.engine.graph.build import columns_signature
from graph_task_factory.engine.models import DatabaseType, QueryResult, TableInfo
from graph_task_factory.utils.task_package import TableState, TaskPackage

ANSWERS, STALE, NOT_CHECKED = "answers", "stale", "not_checked"
STANDINGS = (ANSWERS, STALE, NOT_CHECKED)

# A result with more rows than a task may have is not the task's result. The same bound a task is held to.
MAX_ROWS = 500
# Failures that say nothing about a task: the database was not reached, or a query ran out of time.
_NOT_THE_TASKS = frozenset(
    {Failure.NAME_NOT_FOUND, Failure.NO_ANSWER, Failure.NOT_ENCRYPTED, Failure.SIGN_IN_REFUSED, Failure.TOO_LONG}
)


class TablesNow:
    """How the tables of a database stand now, each looked at once however many tasks read it.

    `change` says what differs from a state a package recorded: its columns,
    then its checksum where one was recorded, else its row count.
    """

    def __init__(self, connector: Connector) -> None:
        self._connector = connector
        self._tables: dict[str, TableInfo] | None = None
        self._unreadable = ""
        self._counts: dict[str, int | str] = {}
        self._checksums: dict[str, str | None | ConnectorError] = {}

    def _read(self) -> dict[str, TableInfo]:
        if self._tables is None:
            try:
                self._tables = {t.name: t for t in self._connector.read_schema().tables}
            except ConnectorError as e:
                self._tables, self._unreadable = {}, f"could not be read: {e}"
        return self._tables

    def change(self, state: TableState) -> str | None:
        """What differs now from the recorded state, in a few words; None when nothing is seen to."""
        tables = self._read()
        if self._unreadable:
            return self._unreadable
        now = tables.get(state.name)
        if now is None:
            return "no longer exists"
        if state.signature and columns_signature(now) != state.signature:
            return "its columns changed"
        try:
            if state.checksum is not None:
                if state.name not in self._checksums:
                    self._checksums[state.name] = self._connector.checksum_table(state.name)
                if self._checksums[state.name] != state.checksum:
                    return "its contents changed"
            elif state.rows is not None:
                if state.name not in self._counts:
                    self._counts[state.name] = self._connector.count_rows(state.name)
                if self._counts[state.name] != state.rows:
                    return "its row count changed"
        except ConnectorError as e:
            return f"could not be read: {e}"
        return None

    def changes(self, package: TaskPackage) -> dict[str, str]:
        """For each table the task reads that differs now: what differs."""
        found = {state.name: self.change(state) for state in package.tables}
        return {name: how for name, how in found.items() if how is not None}


@dataclass(frozen=True)
class DataCheck:
    """How one task stands against the database as it is now."""

    # answers, stale or not_checked.
    standing: str
    # Why it is stale, or why it could not be checked. Empty when it answers. Never a row.
    reason: str = ""
    # The tables it reads that have changed since it was validated, each with what changed.
    changed: dict[str, str] = field(default_factory=dict)


def check(package: TaskPackage, connector: Connector, tables: TablesNow | None = None) -> DataCheck:
    """Whether the package's reference SQL still returns its recorded result.

    Pass the same `tables` for every task of one check, so that each table is
    looked at once.
    """
    changed = (tables or TablesNow(connector)).changes(package)
    try:
        database_type = DatabaseType(package.dialect)
        refused = sql.not_read_only(sql.parse(package.sql, database_type))
    except (SqlError, ValueError) as e:
        return DataCheck(STALE, f"Its reference SQL cannot be read: {e}", changed)
    if refused:
        return DataCheck(STALE, f"Its reference SQL is not one read-only query: {refused}", changed)
    try:
        now = connector.run(package.sql, MAX_ROWS)
    except ConnectorError as e:
        return _did_not_run(package, connector, e, changed)
    expected = QueryResult(columns=package.columns, rows=package.rows)
    if now.truncated or not same_answer(expected, now):
        return DataCheck(STALE, "Its reference SQL no longer returns the result it was validated with.", changed)
    return DataCheck(ANSWERS, "", changed)


def _did_not_run(
    package: TaskPackage, connector: Connector, error: ConnectorError, changed: dict[str, str]
) -> DataCheck:
    """The reference SQL did not run: is that the task's doing, or was the database not there to ask?"""
    if error.kind in _NOT_THE_TASKS:
        return DataCheck(NOT_CHECKED, f"It could not be checked: {error}", changed)
    try:
        connector.explain(package.sql)
    except ConnectorError as e:
        if e.kind in _NOT_THE_TASKS:
            return DataCheck(NOT_CHECKED, f"It could not be checked: {e}", changed)
        # The database is there and will not plan it: a table or a column it reads is gone or changed.
        return DataCheck(STALE, f"Its reference SQL can no longer be run: {e}", changed)
    # It can be planned and did not run: nothing was learned about its result.
    return DataCheck(NOT_CHECKED, f"It could not be checked: its reference SQL did not run: {error}", changed)
