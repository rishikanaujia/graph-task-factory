"""Checking a task again: still answers, stale, or not checked. The database is a small SQLite file the test changes."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from graph_task_factory.engine import recheck
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import ConnectorError, Failure
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.tests.test_revalidate import packaged  # noqa: F401
from graph_task_factory.utils import task_package
from graph_task_factory.utils.task_package import TaskPackage


def change(database: Path, *statements: str) -> None:
    conn = sqlite3.connect(database)
    for statement in statements:
        conn.execute(statement)
    conn.commit()
    conn.close()


@pytest.fixture
def package(packaged: Path) -> TaskPackage:  # noqa: F811
    """A sound task on the sales database: web orders of enterprise customers, totalled by region."""
    return task_package.read(packaged)


@pytest.fixture
def connector(sales_paths: tuple[Path, Path]) -> Iterator[Connector]:
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))) as opened:
        yield opened


def test_a_task_on_unchanged_data_still_answers(package: TaskPackage, connector: Connector) -> None:
    """The reference SQL returns the recorded result, and no table is reported."""
    assert recheck.check(package, connector) == recheck.DataCheck("answers", "", {})


def test_a_change_that_moves_the_result_makes_the_task_stale_and_no_row_is_in_the_reason(
    sales_paths: tuple[Path, Path], package: TaskPackage, connector: Connector
) -> None:
    """One order's amount changed: the table is reported, and the task no longer returns its result."""
    change(sales_paths[0], "UPDATE orders SET amount = amount + 1000 WHERE order_ref = 'O0000'")
    found = recheck.check(package, connector)
    assert found.standing == "stale" and found.changed == {"orders": "its contents changed"}
    assert found.reason == "Its reference SQL no longer returns the result it was validated with."
    assert "North" not in found.reason and "1700" not in found.reason


def test_a_changed_table_that_leaves_the_result_alone_is_reported_and_the_task_still_answers(
    sales_paths: tuple[Path, Path], package: TaskPackage, connector: Connector
) -> None:
    """A region the task does not return is renamed: the table changed, the result did not, the task is not stale."""
    change(sales_paths[0], "UPDATE regions SET region_name = 'Isles' WHERE region_cd = 'IS'")
    found = recheck.check(package, connector)
    assert (found.standing, found.reason, found.changed) == ("answers", "", {"regions": "its contents changed"})


def test_a_table_or_a_column_that_is_gone_makes_the_task_stale_with_the_databases_reason(
    sales_paths: tuple[Path, Path], package: TaskPackage, connector: Connector
) -> None:
    """The SQL can no longer be planned: stale, saying so, with the table named as gone."""
    change(sales_paths[0], "DROP TABLE regions")
    found = recheck.check(package, connector)
    assert found.standing == "stale" and found.reason.startswith("Its reference SQL can no longer be run:")
    assert found.changed == {"regions": "no longer exists"}


class Failing:
    """A connector whose queries fail in a chosen way; everything else is the real one's."""

    def __init__(self, real: Connector, run: ConnectorError | None, explain: ConnectorError | None) -> None:
        self._real, self._run, self._explain = real, run, explain

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def run(self, sql: str, max_rows: int) -> Any:
        if self._run is not None:
            raise self._run
        return self._real.run(sql, max_rows)

    def explain(self, sql: str) -> None:
        if self._explain is not None:
            raise self._explain
        self._real.explain(sql)


def test_sql_that_is_not_one_read_only_query_is_stale_and_is_never_sent(
    package: TaskPackage, connector: Connector, sales_paths: tuple[Path, Path]
) -> None:
    """A package whose SQL would write, or cannot be read, or is for a database that is not one: nothing of it
    is sent. The connector here fails any statement it is given, and none of these is said to have failed."""
    never = Failing(connector, ConnectorError("a statement was sent"), ConnectorError("a statement was planned"))
    writes = recheck.check(package.model_copy(update={"sql": "DELETE FROM orders"}), never)  # type: ignore[arg-type]
    assert writes.standing == "stale" and "not one read-only query" in writes.reason
    unreadable = recheck.check(package.model_copy(update={"sql": "SELECT FROM WHERE"}), never)  # type: ignore[arg-type]
    assert unreadable.standing == "stale" and "cannot be read" in unreadable.reason
    foreign = recheck.check(package.model_copy(update={"dialect": "oracle"}), never)  # type: ignore[arg-type]
    assert foreign.standing == "stale" and "sent" not in foreign.reason
    with sqlite3.connect(sales_paths[0]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 600


@pytest.mark.parametrize(
    ("run", "explain", "standing", "said"),
    [
        (ConnectorError("the database did not answer", Failure.NO_ANSWER), None, "not_checked", "could not be checked"),
        (ConnectorError("the query took too long", Failure.TOO_LONG), None, "not_checked", "could not be checked"),
        (
            ConnectorError("something broke"),
            ConnectorError("the database did not answer", Failure.NO_ANSWER),
            "not_checked",
            "did not answer",
        ),
        (ConnectorError("something broke"), None, "not_checked", "did not run: something broke"),
        (
            ConnectorError("no such column"),
            ConnectorError("no such column: c.segment"),
            "stale",
            "can no longer be run",
        ),
    ],
)
def test_a_check_that_could_not_be_made_is_not_checked_and_never_stale(
    package: TaskPackage,
    connector: Connector,
    run: ConnectorError,
    explain: ConnectorError | None,
    standing: str,
    said: str,
) -> None:
    """The database not reached, a query out of time, or a failure the database can still plan around: nothing
    was learned about the task. Only SQL the database will not plan makes it stale."""
    found = recheck.check(package, Failing(connector, run, explain))  # type: ignore[arg-type]
    assert found.standing == standing and said in found.reason


def test_each_table_is_looked_at_once_however_many_tasks_read_it(package: TaskPackage, connector: Connector) -> None:
    """Three tasks reading the same three tables: the tables cost what one task's would."""
    before = connector.queries_sent
    recheck.check(package, connector)
    one = connector.queries_sent - before
    shared = recheck.TablesNow(connector)
    before = connector.queries_sent
    for _ in range(3):
        assert recheck.check(package, connector, shared).standing == "answers"
    three = connector.queries_sent - before
    # Each further task costs its own reference SQL and nothing for the tables.
    assert three == one + 2
