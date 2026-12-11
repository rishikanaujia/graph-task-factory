"""Checks of tasks' data in the application: when one may start, starting one, and what is said of a task
(docs/product/R5.md).

What a check is and how it lives is in `dal/data_checks.py`; the builder carries it out. Here is what a
person may ask for and what each asking records.

A check needs no graph and no model: it runs each task's reference SQL on the database as it is now. So it
may start whenever the connection has a task to check and no check of it is under way.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import data_checks
from graph_task_factory.dal import tasks as task_records
from graph_task_factory.dal.models import Connection, DataCheck, Task, User
from graph_task_factory.server import audit
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.jobs import Jobs, JobsUnavailable
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils.jobs import CHECK_DATA


@dataclass(frozen=True)
class Readiness:
    """Whether a check of a connection's tasks may start now."""

    # Empty when one may start. Otherwise one word and a sentence.
    code: str = ""
    reason: str = ""
    # How many tasks a check of the connection would cover.
    tasks: int = 0

    @property
    def ready(self) -> bool:
        return not self.code


def to_cover(db: Db, connection: Connection) -> int:
    """How many tasks a check of the connection would cover: those not rejected in review."""
    counts = task_records.counts(db, [connection.id])
    return counts[task_records.WAITING] + counts[task_records.APPROVED]


def readiness(db: Db, settings: Settings, connection: Connection, at: datetime) -> Readiness:
    """Why a check of this connection may not start now, or that it may. Reads only."""
    covered = to_cover(db, connection)
    latest = data_checks.of_connections(db, [connection.id], 1)
    if latest and data_checks.unfinished(latest[0], at, settings.check_patience):
        return Readiness("already_checking", "A check of this connection's tasks is already under way.", covered)
    if covered == 0:
        return Readiness("nothing_to_check", "This connection has no task to check yet.", covered)
    return Readiness(tasks=covered)


def start(
    db: Db, settings: Settings, connection: Connection, task: Task | None, *, actor: User, at: datetime
) -> DataCheck:
    """Add a queued check of the connection's tasks, or of the one task named, with its audit entry. Does not
    commit. Refused, with the reason, when one may not start."""
    ready = readiness(db, settings, connection, at)
    if ready.code == "already_checking" or (task is None and not ready.ready):
        raise ApiError(409, ready.code, ready.reason)
    try:
        check = data_checks.start(
            db, connection.id, actor.id, at, settings.check_patience, task_id=task.id if task is not None else None
        )
    except data_checks.AlreadyChecking as e:
        raise ApiError(409, "already_checking", "A check of this connection's tasks is already under way.") from e
    details: dict[str, object] = {"id": str(connection.id), "check": str(check.id)}
    audit.record(
        db,
        at=at,
        actor=actor,
        action="tasks.check_started",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details=details | ({"task": str(task.id)} if task is not None else {"tasks": ready.tasks}),
    )
    return check


def send(db: Db, jobs: Jobs, check: DataCheck, at: datetime) -> bool:
    """Hand a committed check to the builder. If that cannot be done, mark it failed, commit, and return False."""
    try:
        jobs.send(CHECK_DATA, str(check.id))
        return True
    except JobsUnavailable:
        data_checks.fail_unstarted(db, check, at, "The check could not be started: the job queue is not answering.")
        db.commit()
        db.refresh(check)
        return False


def not_checked_lately(
    db: Db, connection_id: uuid.UUID, entries: list[task_records.Listed], since: datetime | None
) -> list[uuid.UUID]:
    """The tasks whose current revision has no check that learned something since `since` (the moment the
    connection's graph was last built), and was not itself validated since then.

    With no graph there is no such moment, and a task never checked is the only kind named.
    """
    held = data_checks.standing_of(db, [entry.revision.id for entry in entries])
    stale = []
    for entry in entries:
        check = held.get(entry.revision.id)
        seen = max(entry.revision.created_at, check.checked_at) if check is not None else entry.revision.created_at
        if check is None and since is None or since is not None and seen < since:
            stale.append(entry.task.id)
    return stale
