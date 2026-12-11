"""Asking a solver for SQL and running it: the one place a solver's SQL is checked and run.

A solver's SQL is a model's SQL. It is parsed and must be a single read-only
statement, of the scope's tables and of no column that is off limits, before
any of it runs, and it runs with the same row limit as reference SQL. Anything
that goes wrong is an outcome with its reason, never an exception: a solver
that gives no usable answer has not solved the task.
"""

from __future__ import annotations

from dataclasses import dataclass

from graph_task_factory.engine import sql
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import ConnectorError, LLMError, SqlError
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import DatabaseType, QueryResult
from graph_task_factory.engine.solvers.schema import solve


@dataclass(frozen=True)
class SolverRun:
    """One answer from a solver. `result` is set only when its SQL ran; `problem` says why when it did not."""

    sql: str = ""
    result: QueryResult | None = None
    problem: str = ""
    # False when the model gave no usable answer at all: it could not be reached, or what it said was not SQL
    # in the form asked for. Several of those in a row is a model that cannot be used, not a hard task.
    answered: bool = True


@dataclass(frozen=True)
class Readable:
    """What a solver's SQL may read: the scope's tables with their columns, and the columns that are off limits."""

    tables: dict[str, set[str]]
    off_limits: set[tuple[str, str]]


def run_written(
    written: str, database_type: DatabaseType, connector: Connector, max_rows: int, readable: Readable
) -> SolverRun:
    """Run SQL a solver wrote, if it is one read-only query that keeps to what it may read.

    The same rules as reference SQL, from the same functions: one statement, a
    read, calling only what a task's SQL may call, of the scope's tables, and
    of no column that is off limits. A solver is a model like the author; its
    SQL is no more to be run on trust.
    """
    try:
        tree = sql.parse(written, database_type)
        reason = sql.not_read_only(tree)
        beyond = None if reason else sql.beyond_the_scope(tree, readable.tables, readable.off_limits)
    except SqlError as e:
        return SolverRun(sql=written, problem=f"unreadable SQL: {e}")
    if reason:
        return SolverRun(sql=written, problem=f"refused: {reason}")
    if beyond is not None:
        return SolverRun(sql=written, problem=f"refused: {beyond.says()}")
    try:
        return SolverRun(sql=written, result=connector.run(written, max_rows))
    except ConnectorError as e:
        return SolverRun(sql=written, problem=f"did not run: {e}")


def ask_and_run(
    solver: LLMClient,
    question: str,
    shown: str,
    database_type: DatabaseType,
    connector: Connector,
    max_rows: int,
    readable: Readable,
) -> SolverRun:
    """Have `solver` write SQL for `question` given `shown`, and run it if it may be run."""
    try:
        written = solve(solver, question, shown, database_type)
    except LLMError as e:
        return SolverRun(problem=f"no answer: {e}", answered=False)
    return run_written(written, database_type, connector, max_rows, readable)
