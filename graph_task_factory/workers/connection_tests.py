"""The job that tests a connection (docs/platform/P2.md).

Given a test's id, it claims the test, checks the connection's address again,
opens the sealed password, has the engine check the connection, and writes what
was found. When the check connected, the tables and views it read are kept as
the connection's catalogue, which a scope is chosen from. It is the only code that holds a connection's password in the
clear, and it holds it for the length of one check.

No transaction on the platform database is open while it connects out: the
claim is committed first, and the result is written in a second transaction
that takes effect only if the test is still this run's.

Whatever goes wrong, the test ends with a reason. A failure nobody foresaw is
recorded as such with a fixed sentence, and its detail goes to the log, not to
the screen.
"""

from __future__ import annotations

import logging
import traceback
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import connection_tests as tests
from graph_task_factory.dal import scopes
from graph_task_factory.dal.models import Connection
from graph_task_factory.engine.connection_check import ConnectionCheck, check_connection
from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.utils.addresses import Resolver
from graph_task_factory.workers.connecting import CannotConnect, connection_settings
from graph_task_factory.workers.settings import WorkerSettings

log = logging.getLogger(__name__)

Check = Callable[[ConnectionSettings], ConnectionCheck]


def _now() -> datetime:
    return datetime.now(UTC)


def _failed(outcome: str, detail: str) -> dict[str, Any]:
    return {"succeeded": False, "outcome": outcome, "detail": detail}


def _carry_out(
    connection: Connection, settings: WorkerSettings, check: Check, resolve: Resolver | None
) -> dict[str, Any]:
    """Test one connection and return the columns to write."""
    try:
        found = check(connection_settings(connection, settings, resolve))
    except CannotConnect as e:
        return _failed(e.outcome, e.detail)
    access = found.write_access
    return {
        # Not a column of the test: taken out again by the caller and kept as the connection's catalogue.
        "listed": None if found.listed is None else [t.model_dump(mode="json") for t in found.listed],
        "succeeded": found.ok,
        "outcome": found.outcome.value,
        "detail": found.detail,
        "tables": found.tables,
        "views": found.views,
        "can_write": access.can_write if access else None,
        "write_reason": access.reason if access else "",
        "was_encrypted": found.encrypted,
        "server_version": found.server_version,
        "seconds": found.seconds,
    }


def run_connection_test(
    session_factory: sessionmaker[Session],
    test_id: uuid.UUID,
    settings: WorkerSettings,
    *,
    check: Check = check_connection,
    resolve: Resolver | None = None,
    now: Callable[[], datetime] = _now,
) -> bool:
    """Carry out one queued test. True when its result was written; False when it was not this run's to do.

    `check`, `resolve` and `now` are replaced in tests.
    """
    with session_factory() as db:
        test = tests.claim(db, test_id, now(), settings.patience)
        connection = db.get(Connection, test.connection_id) if test is not None else None
        db.commit()
    if test is None or connection is None:
        log.info("connection test %s: not there to take", test_id)
        return False

    try:
        found = _carry_out(connection, settings, check, resolve)
    except Exception as e:
        # Anything unforeseen still ends the test with a reason. The engine's own
        # failures never arrive here: its check returns them. Where it happened
        # is logged; the exception's own text is not, because nothing promises
        # that an error nobody foresaw leaves out what it was handling.
        where = "".join(traceback.format_tb(e.__traceback__))
        log.error("connection test %s failed unexpectedly: %s\n%s", test_id, type(e).__name__, where)
        found = _failed(tests.UNEXPECTED, "The test failed in a way that was not expected. The details are in the log.")

    listed = found.pop("listed", None)
    with session_factory() as db:
        finished = now()
        written = tests.finish(db, test, finished, **found)
        if written and listed is not None:
            # In the same transaction as the result, and only by the run whose result it is:
            # what a scope is chosen from is what the latest finished test read.
            scopes.keep_catalogue(db, connection.id, finished, listed)
        db.commit()
    log.info("connection test %s: %s%s", test_id, found["outcome"], "" if written else " (no longer wanted)")
    return written
