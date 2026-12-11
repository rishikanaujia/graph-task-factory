"""The job that checks whether a connection's tasks still return their results (docs/product/R5.md).

Given a check's id, it claims it, opens the connection's database read-only,
and for each task the check covers reads the task's package and has the engine
check it (`engine/recheck.py`). Each task's standing is written as it is
decided, so a check that dies half-way has lost nothing it found.

It runs on the builder: it needs the database and the packages and no model.
No transaction on the platform database is open while the customer's database
is being waited for. No row of any result is written or logged.

**A database that cannot be reached fails the check and changes no task's
standing.** A task whose package cannot be read is not checked, and says so;
the check goes on.

`follow_build` adds the check that follows a build that succeeded.
"""

from __future__ import annotations

import logging
import traceback
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds, data_checks
from graph_task_factory.dal.models import Connection, DataCheck, GraphBuild
from graph_task_factory.engine import recheck
from graph_task_factory.engine.connectors import Connector, connect
from graph_task_factory.engine.errors import ConnectorError
from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.utils import task_package
from graph_task_factory.utils.addresses import Resolver
from graph_task_factory.workers import stores
from graph_task_factory.workers.connecting import CannotConnect, connection_settings
from graph_task_factory.workers.settings import WorkerSettings

log = logging.getLogger(__name__)

# After this many tasks in a row that could not be checked because the database gave no answer, the
# database is taken to be gone and the check stops: going on would find the same of every task left.
STOP_AFTER_UNCHECKED = 3


def _now() -> datetime:
    return datetime.now(UTC)


class _Abandoned(Exception):
    """The check is no longer this job's. Nothing more is written."""


class _Failed(Exception):
    """The check ends here as failed, for the reason given."""


def _carry_out(
    sessions: sessionmaker[Session],
    check: DataCheck,
    connection: Connection,
    settings: WorkerSettings,
    open_connector: Callable[[ConnectionSettings], Connector],
    resolve: Resolver | None,
    now: Callable[[], datetime],
) -> None:
    """Check every task the check covers. Raises `_Failed` when it cannot go on, and `_Abandoned`."""
    with sessions() as db:
        wanted = [(task.id, revision.id, revision.package) for task, revision in data_checks.to_check(db, check)]
        taken = data_checks.taken_up(db, check, now(), len(wanted))
        db.commit()
    if not taken:
        raise _Abandoned
    if not wanted:
        return
    try:
        source = connection_settings(connection, settings, resolve)
    except CannotConnect as e:
        raise _Failed(e.detail) from None
    try:
        opened = open_connector(source)
    except ConnectorError as e:
        raise _Failed(f"The database could not be reached, so no task was checked: {e}") from None
    with opened as connector:
        tables = recheck.TablesNow(connector)
        unanswered = 0
        for task_id, revision_id, place in wanted:
            folder = stores.package_at(settings.data_dir, place)
            try:
                if folder is None:
                    raise task_package.PackageError("its record does not say where its package is")
                package = task_package.read(folder)
            except task_package.PackageError as e:
                # What the package's error says may quote the package: it is logged, not kept.
                log.error("the package of task %s could not be read for a check: %s", task_id, e)
                found = recheck.DataCheck(recheck.NOT_CHECKED, "It could not be checked: its package cannot be read.")
            else:
                found = recheck.check(package, connector, tables)
                unanswered = unanswered + 1 if found.standing == recheck.NOT_CHECKED else 0
            with sessions() as db:
                written = data_checks.record(db, check, revision_id, now(), found.standing, found.reason, found.changed)
                db.commit()
            if not written:
                raise _Abandoned
            if unanswered >= STOP_AFTER_UNCHECKED:
                raise _Failed(
                    f"The check was stopped: {STOP_AFTER_UNCHECKED} tasks in a row could not be checked. "
                    "The database may have stopped answering. What was checked before is kept."
                )


def run_data_check(
    session_factory: sessionmaker[Session],
    check_id: uuid.UUID,
    settings: WorkerSettings,
    *,
    open_connector: Callable[[ConnectionSettings], Connector] = connect,
    resolve: Resolver | None = None,
    now: Callable[[], datetime] = _now,
) -> bool:
    """Carry out one check. True when how it ended was written; False when it was not this job's.

    `open_connector`, `resolve` and `now` are replaced in tests.
    """
    with session_factory() as db:
        check = data_checks.claim(db, check_id, now())
        connection = db.get(Connection, check.connection_id) if check is not None else None
        db.commit()
    if check is None or connection is None:
        log.info("data check %s: not there to take", check_id)
        return False
    status, stopped = "finished", ""
    try:
        _carry_out(session_factory, check, connection, settings, open_connector, resolve, now)
    except _Abandoned:
        log.info("data check %s: no longer this job's; left as it is", check_id)
        return False
    except _Failed as e:
        status, stopped = "failed", str(e)
    except stores.NoDataDirectory as e:
        status, stopped = "failed", f"This worker has nowhere to read tasks from: {e}."
    except ConnectorError as e:
        status, stopped = "failed", f"The database could not be read, so the check stopped: {e}"
    except Exception as e:
        # Where it happened is logged; the exception's own text, which may quote a value, is not.
        where = "".join(traceback.format_tb(e.__traceback__))
        log.error("data check %s failed unexpectedly: %s\n%s", check_id, type(e).__name__, where)
        status = "failed"
        stopped = "The check failed in a way that was not expected. The details are in the builder's log."
    with session_factory() as db:
        written = data_checks.finish(db, check, now(), status, stopped)
        db.commit()
    log.info("data check %s: %s%s", check_id, status, "" if written else " (no longer this job's)")
    return written


def follow_build(
    session_factory: sessionmaker[Session],
    build_id: uuid.UUID,
    settings: WorkerSettings,
    now: Callable[[], datetime] = _now,
) -> uuid.UUID | None:
    """Add the check that follows a build, and return its id; None when there is none to make.

    Only for a build that succeeded and is the connection's graph, of a
    connection that has a task to check, and not while a check of it is
    already under way: that one is looking at the same data.
    """
    with session_factory() as db:
        build = db.get(GraphBuild, build_id)
        if build is None or build.status != "succeeded":
            return None
        current = builds.current(db, [build.connection_id]).get(build.connection_id)
        if current is None or current.id != build.id:
            return None
        try:
            check = data_checks.start(
                db, build.connection_id, None, now(), settings.check_patience, origin="build", build_id=build.id
            )
        except data_checks.AlreadyChecking:
            return None
        if not data_checks.to_check(db, check):
            # Nothing to check: no record is left of a check that would have looked at nothing.
            db.rollback()
            return None
        db.commit()
        return check.id
