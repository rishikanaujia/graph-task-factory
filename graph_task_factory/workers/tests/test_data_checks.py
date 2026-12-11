"""The job that checks tasks' data: what it writes as it goes, every way it ends, and the check that follows a build.

The database is a small SQLite file that the tests change, and the tasks'
packages are real packages where a run would have put them.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds, data_checks, runs, tasks
from graph_task_factory.dal.data_checks import Found
from graph_task_factory.dal.models import Connection, DataCheck
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import ConnectorError, Failure
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.tests.conftest import sales_paths  # noqa: F401
from graph_task_factory.utils import task_package
from graph_task_factory.utils.jobs import BUILD_QUEUE, CHECK_DATA, QUEUES
from graph_task_factory.utils.task_package import Check, TableState, TaskPackage
from graph_task_factory.workers import stores
from graph_task_factory.workers.app import make_app
from graph_task_factory.workers.data_checks import follow_build, run_data_check
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.tests.conftest import KEYS, NOW

# Three tasks: a question, its reference SQL and the table it reads.
TASKS = [
    ("How many orders were placed by Phone?", "SELECT COUNT(*) FROM orders WHERE channel = 'Phone'", "orders"),
    ("How many regions are there?", "SELECT COUNT(*) FROM regions", "regions"),
    ("How many customers are in the GOV segment?", "SELECT COUNT(*) FROM customers WHERE segment = 'GOV'", "customers"),
]
PATIENCE = data_checks.CheckPatience()


def resolve(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def settings(tmp_path: Path) -> WorkerSettings:
    return WorkerSettings(database_url="unused", secrets_private_key=KEYS[1], data_dir=tmp_path / "data")


@pytest.fixture
def ready(
    db: Session,
    make_connection: Callable[..., Connection],
    settings: WorkerSettings,
    sales_paths: tuple[Path, Path],  # noqa: F811
) -> SimpleNamespace:
    """A connection with three accepted tasks, their packages on disk, each recording its table's row count."""
    connection = make_connection()
    source = ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))
    with connect(source) as connector:
        results = [connector.run(sql, 500) for _, sql, _ in TASKS]
        counts = {table: connector.count_rows(table) for _, _, table in TASKS}
    run = runs.start(db, connection.id, uuid.uuid4(), {"count": 3}, 7, None, NOW)
    mine = runs.claim(db, run.id, NOW, runs.RunPatience())
    proposals = [{"proposal": {}, "title": f"T{i}", "shape": "aggregate", "difficulty": "easy"} for i in range(3)]
    runs.store_proposals(db, mine, NOW, proposals, {})
    folders, made = [], []
    for n, (row, (question, sql, table), result) in enumerate(
        zip(runs.pending_tasks(db, run.id), TASKS, results, strict=True)
    ):
        package = TaskPackage(
            id=f"r-{row.place:03d}",
            title=row.title,
            question=question,
            sql=sql,
            dialect="sqlite",
            shape="aggregate",
            tables=(TableState(name=table, rows=counts[table]),),
            snapshot="s-1",
            facets={"difficulty": "easy"},
            columns=result.columns,
            rows=result.rows,
            checks=(Check(name="sql_runs", passed=True, detail="It ran."),),
        )
        folder = stores.package_path(settings.data_dir, connection.id, run.id, row.id)
        task_package.write(folder, package)
        found = {"question": question, "package": stores.package_location(connection.id, run.id, row.id)}
        assert tasks.record_accepted(db, mine, row.id, later(n), found, tables=[table], result_hash="h", snapshot="s-1")
        folders.append(folder)
        made.append(tasks.by_run_task(db, [row.id])[row.id])
    runs.finish(db, mine, later(5), "finished")
    db.commit()
    return SimpleNamespace(
        connection=connection, source=source, database=sales_paths[0], folders=folders, tasks=made, run=run
    )


def asked(db: Session, ready: SimpleNamespace, at: datetime = NOW, **more: Any) -> DataCheck:
    check = data_checks.start(db, ready.connection.id, None, at, PATIENCE, **more)
    db.commit()
    return check


def carry_out(
    ready: SimpleNamespace,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    check: DataCheck,
    at: datetime = NOW,
    **replaced: Any,
) -> bool:
    given = {"open_connector": lambda _settings: connect(ready.source), "resolve": resolve, "now": lambda: at}
    return run_data_check(session_factory, check.id, settings, **(given | replaced))


def standings(db: Session, ready: SimpleNamespace) -> list[str]:
    db.expire_all()
    held = data_checks.standing_of(db, [entry.revision.id for entry in ready.tasks])
    return [held[e.revision.id].standing if e.revision.id in held else "not_checked" for e in ready.tasks]


def change(database: Path, *statements: str) -> None:
    with sqlite3.connect(database) as conn:
        for statement in statements:
            conn.execute(statement)


def test_each_tasks_standing_is_written_and_a_changed_table_does_not_make_a_task_stale(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Unchanged data: all three answer. Then phone orders are removed and a region is added: the first is
    stale; the second, whose count moved, is stale; the third still answers. Nothing is written to the database
    by the check, and no row is kept."""
    first = asked(db, ready)
    assert carry_out(ready, session_factory, settings, first)
    db.refresh(first)
    assert (first.status, first.tasks, first.stopped, first.finished_at) == ("finished", 3, "", NOW)
    assert data_checks.found(db, [first.id])[first.id] == Found(answers=3)
    assert standings(db, ready) == ["answers", "answers", "answers"]

    change(
        ready.database,
        "DELETE FROM orders WHERE channel = 'Phone' AND rowid % 2 = 0",
        "INSERT INTO regions VALUES ('XX', 'Elsewhere')",
        "UPDATE customers SET customer_name = 'Renamed' WHERE segment = 'ENT'",
    )
    second = asked(db, ready, later(60))
    assert carry_out(ready, session_factory, settings, second, at=later(61))
    assert standings(db, ready) == ["stale", "stale", "answers"]
    held = data_checks.standing_of(db, [e.revision.id for e in ready.tasks])
    stale = held[ready.tasks[0].revision.id]
    assert stale.reason == "Its reference SQL no longer returns the result it was validated with."
    assert stale.changed == [{"table": "orders", "how": "its row count changed"}] and stale.checked_at == later(61)
    assert held[ready.tasks[2].revision.id].changed == [], "its rows were renamed, and none added or removed"
    assert data_checks.found(db, [second.id])[second.id] == Found(answers=1, stale=2)
    with sqlite3.connect(ready.database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM regions").fetchone()[0] == 7


def test_a_check_of_one_task_checks_that_task_only(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Asked for from a task's page: one answer, and the other tasks are as they were."""
    check = asked(db, ready, task_id=ready.tasks[1].task.id)
    assert carry_out(ready, session_factory, settings, check)
    db.refresh(check)
    assert check.tasks == 1 and standings(db, ready) == ["not_checked", "answers", "not_checked"]


def test_a_task_whose_package_cannot_be_read_is_not_checked_and_the_check_goes_on(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """A damaged package: nothing is learned of that task, the reason quotes nothing of it, the others are checked."""
    (ready.folders[0] / "question.md").unlink()
    check = asked(db, ready)
    assert carry_out(ready, session_factory, settings, check)
    db.refresh(check)
    assert check.status == "finished" and standings(db, ready) == ["not_checked", "answers", "answers"]
    (unread,) = [c for c in data_checks.history(db, ready.tasks[0].revision.id)]
    assert unread.reason == "It could not be checked: its package cannot be read."
    assert data_checks.found(db, [check.id])[check.id] == Found(answers=2, not_checked=1)


@pytest.mark.parametrize("broken", ["address", "connect", "unexpected"])
def test_a_database_that_cannot_be_reached_fails_the_check_and_changes_no_standing(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    ready: SimpleNamespace,
    broken: str,
) -> None:
    """An address that may not be connected to, a database that does not answer, or something that breaks: the
    check fails saying why, quoting no value, and every task stands as it did."""
    assert carry_out(ready, session_factory, settings, asked(db, ready))
    before = standings(db, ready)
    replaced: dict[str, Any] = {}
    if broken == "address":
        replaced["resolve"] = lambda _host, _port: ["10.0.0.5"]
        said = ""
    elif broken == "connect":

        def refuse(_settings: ConnectionSettings) -> Any:
            raise ConnectorError("the database did not answer", Failure.NO_ANSWER)

        replaced["open_connector"] = refuse
        said = "The database could not be reached, so no task was checked: the database did not answer"
    else:

        def explode(_settings: ConnectionSettings) -> Any:
            raise RuntimeError("the value hunter2 was in here")

        replaced["open_connector"] = explode
        said = "The check failed in a way that was not expected. The details are in the builder's log."
    check = asked(db, ready, later(60))
    assert carry_out(ready, session_factory, settings, check, at=later(61), **replaced)
    db.refresh(check)
    assert check.status == "failed" and check.stopped and (not said or check.stopped == said)
    assert "hunter2" not in check.stopped
    assert standings(db, ready) == before and data_checks.found(db, [check.id])[check.id] == Found()


class GoesAway:
    """A connector that answers the first statement of a task's and then stops answering."""

    def __init__(self, real: Any) -> None:
        self._real, self.ran = real, 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def __enter__(self) -> GoesAway:
        self._real.__enter__()
        return self

    def __exit__(self, *exc: object) -> None:
        self._real.__exit__(*exc)

    def run(self, sql: str, max_rows: int) -> Any:
        self.ran += 1
        if self.ran > 1:
            raise ConnectorError("the database did not answer", Failure.NO_ANSWER)
        return self._real.run(sql, max_rows)


def test_a_database_that_stops_answering_stops_the_check_and_what_was_checked_is_kept(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    ready: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first task is checked, then the database goes: after tasks in a row that could not be checked, the
    check fails and says so. No task is called stale for it."""
    monkeypatch.setattr("graph_task_factory.workers.data_checks.STOP_AFTER_UNCHECKED", 2)
    check = asked(db, ready)
    assert carry_out(
        ready, session_factory, settings, check, open_connector=lambda _settings: GoesAway(connect(ready.source))
    )
    db.refresh(check)
    assert check.status == "failed" and "2 tasks in a row could not be checked" in check.stopped
    assert standings(db, ready) == ["answers", "not_checked", "not_checked"]
    assert data_checks.found(db, [check.id])[check.id] == Found(answers=1, not_checked=2)


def test_a_check_is_carried_out_once_and_one_taken_up_elsewhere_writes_nothing_more(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """A second delivery finds nothing to claim. A check given up on while it ran stops at its next answer."""
    check = asked(db, ready)
    assert carry_out(ready, session_factory, settings, check)
    assert not carry_out(ready, session_factory, settings, check)
    assert not run_data_check(session_factory, uuid.uuid4(), settings)

    second = asked(db, ready, later(10))

    def given_up(source: ConnectionSettings) -> Any:
        # While the job is connecting, the check is written off and another takes its place.
        with session_factory() as other:
            held = other.get(DataCheck, second.id)
            held.status, held.stopped = "failed", "Given up on."
            other.commit()
        return connect(ready.source)

    assert not carry_out(ready, session_factory, settings, second, at=later(11), open_connector=given_up)
    assert data_checks.found(db, [second.id])[second.id] == Found()


def test_a_build_that_succeeds_is_followed_by_a_check_of_the_connections_tasks(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The check names the build and no person. A build that failed, one that is no longer the graph, a
    connection with no task, and a check already under way: none is added."""

    def built(connection: Connection, at: datetime, status: str = "succeeded") -> uuid.UUID:
        build = builds.start(db, connection.id, ["orders"], None, at, builds.BuildPatience())
        builds.finish(db, builds.claim(db, build.id, at), at, status, snapshot="s", report={}, decisions={})
        db.commit()
        return build.id

    failed = built(ready.connection, later(1), "failed")
    assert follow_build(session_factory, failed, settings, lambda: later(2)) is None
    first = built(ready.connection, later(3))
    following = follow_build(session_factory, first, settings, lambda: later(4))
    check = db.get(DataCheck, following)
    assert (check.origin, check.build_id, check.requested_by, check.status) == ("build", first, None, "queued")
    second = built(ready.connection, later(5))
    assert follow_build(session_factory, second, settings, lambda: later(6)) is None, "a check is under way"
    assert carry_out(ready, session_factory, settings, check, at=later(7))
    assert standings(db, ready) == ["answers", "answers", "answers"]
    assert follow_build(session_factory, first, settings, lambda: later(8)) is None, "no longer the graph"
    assert follow_build(session_factory, second, settings, lambda: later(9)) is not None
    assert follow_build(session_factory, uuid.uuid4(), settings) is None


def test_a_connection_with_no_task_is_not_checked_after_a_build(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    make_connection: Callable[..., Connection],
) -> None:
    """Nothing to check: no check is recorded at all."""
    connection = make_connection()
    build = builds.start(db, connection.id, ["orders"], None, NOW, builds.BuildPatience())
    builds.finish(db, builds.claim(db, build.id, NOW), NOW, "succeeded", snapshot="s", report={}, decisions={})
    db.commit()
    assert follow_build(session_factory, build.id, settings, lambda: later(1)) is None
    assert data_checks.of_connections(db, [connection.id]) == []


def test_the_check_job_has_a_name_and_is_the_builders() -> None:
    """Sent by name to the builds queue, so that it does not wait behind a run; with no time limit."""
    app = make_app(WorkerSettings(database_url="unused", queue_url="memory://"))
    assert CHECK_DATA in app.tasks and QUEUES[CHECK_DATA] == BUILD_QUEUE
    assert app.conf.task_routes[CHECK_DATA] == {"queue": "builds"} and app.tasks[CHECK_DATA].time_limit is None
