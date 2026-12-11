"""Checks of whether tasks still return their results, and how each task's data stands (docs/product/R5.md).

**A check is a record first, and its record is the truth.** `start` adds a
queued check and the database refuses a second unfinished one for the same
connection; `claim` makes it one worker's; `record` writes what was found of
one revision, once; `finish` writes how it ended.

**A revision's standing is its latest check that learned something.** A check
that could not be made ("not checked") does not replace an earlier "answers"
or "stale": nothing was learned, so nothing is unsaid. A revision with no
check that learned anything is not checked.

**A check that stops being heard from did not finish.** What it had found is
kept: each task's standing was written as it was decided. It is not carried
on; it is started again.

A check waiting for the builder waits as long as a build is under way.

Nothing here commits. No row of any result is in these tables.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal import tasks
from graph_task_factory.dal.models import DATA_STANDINGS, DataCheck, Task, TaskDataCheck, TaskRevision

ANSWERS, STALE, NOT_CHECKED = DATA_STANDINGS
# A check that did not finish, as it is read. Not stored: the record still says running.
DID_NOT_FINISH = "did_not_finish"

SILENT_ENV = "GTF_DATA_CHECK_SILENT_SECONDS"


class AlreadyChecking(Exception):
    """The connection has a check that is queued or running."""


@dataclass(frozen=True)
class CheckPatience:
    """How long a running check is believed without a sign of life. A guess.

    It is heard from after each task, and one task is one query of at most 30
    seconds and a few counts, so two minutes of silence is a worker that is gone.
    """

    silent: timedelta = timedelta(seconds=120)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> CheckPatience:
        raw = env.get(SILENT_ENV, "").strip()
        if not raw:
            return cls()
        if not raw.isdigit() or int(raw) < 1:
            raise ValueError(f"{SILENT_ENV} must be a whole number of seconds, at least 1")
        return cls(timedelta(seconds=int(raw)))


def _silent(check: DataCheck, now: datetime, patience: CheckPatience) -> bool:
    heard = check.heard_at or check.claimed_at
    return check.status == "running" and heard is not None and now - heard > patience.silent


def as_read(check: DataCheck, now: datetime, patience: CheckPatience) -> tuple[str, str]:
    """A check's status and sentence as they should be shown now. Writes nothing."""
    if _silent(check, now, patience):
        return "failed", "The check did not finish. What it had checked is kept. Start it again."
    return check.status, check.stopped


def unfinished(check: DataCheck, now: datetime, patience: CheckPatience) -> bool:
    """Whether the check is queued or still believed to be running."""
    return check.status == "queued" or (check.status == "running" and not _silent(check, now, patience))


def start(
    db: Session,
    connection_id: uuid.UUID,
    by: uuid.UUID | None,
    now: datetime,
    patience: CheckPatience,
    *,
    origin: str = "person",
    build_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
) -> DataCheck:
    """Add a queued check of a connection's tasks, or of one of them. Raises `AlreadyChecking` when one is
    under way. One that went silent is written as failed first: its place is needed."""
    held = db.scalars(
        select(DataCheck)
        .where(DataCheck.connection_id == connection_id, DataCheck.status.in_(("queued", "running")))
        .with_for_update()
    ).all()
    for old in held:
        if not _silent(old, now, patience):
            raise AlreadyChecking
        old.status, old.finished_at = "failed", now
        old.stopped = "The check did not finish. What it had checked is kept."
    db.flush()
    check = DataCheck(
        connection_id=connection_id,
        requested_by=by,
        origin=origin,
        build_id=build_id,
        task_id=task_id,
        status="queued",
        requested_at=now,
    )
    try:
        # A savepoint, so that being refused does not undo what the caller did before.
        with db.begin_nested():
            db.add(check)
    except IntegrityError as e:
        raise AlreadyChecking from e
    return check


def claim(db: Session, check_id: uuid.UUID, now: datetime) -> DataCheck | None:
    """Make a queued check this caller's, or return None when it is not there to take. One statement."""
    return db.scalars(
        update(DataCheck)
        .where(DataCheck.id == check_id, DataCheck.status == "queued")
        .values(status="running", claimed_at=now, heard_at=now)
        .returning(DataCheck)
    ).first()


def _mine(check: DataCheck) -> tuple[Any, ...]:
    return (DataCheck.id == check.id, DataCheck.status == "running", DataCheck.claimed_at == check.claimed_at)


def to_check(db: Session, check: DataCheck) -> list[tuple[Task, TaskRevision]]:
    """What the check covers: the current revision of each of the connection's tasks that is not rejected in
    review, the oldest task first; or the one task it names, however it stands in review."""
    if check.task_id is not None:
        entry = tasks.one(db, check.task_id)
        return [(entry.task, entry.revision)] if entry is not None else []
    found, _ = tasks.listed(db, [check.connection_id], limit=100_000)
    kept = [entry for entry in found if entry.standing != tasks.REJECTED]
    return [(entry.task, entry.revision) for entry in reversed(kept)]


def taken_up(db: Session, check: DataCheck, now: datetime, count: int) -> bool:
    """Write how many tasks a claimed check set out to check. False when it is no longer this claimant's."""
    done = db.scalars(
        update(DataCheck).where(*_mine(check)).values(tasks=count, heard_at=now).returning(DataCheck.id)
    ).first()
    return done is not None


def record(
    db: Session,
    check: DataCheck,
    revision_id: uuid.UUID,
    now: datetime,
    standing: str,
    reason: str = "",
    changed: Mapping[str, str] | None = None,
) -> bool:
    """Write what the check found of one revision, once, and that the check is alive.

    False, and nothing written, when the check is no longer this claimant's
    or the revision already has this check's answer.
    """
    if standing not in DATA_STANDINGS:
        raise ValueError(f"{standing!r} is not how a task's data can stand")
    alive = db.scalars(update(DataCheck).where(*_mine(check)).values(heard_at=now).returning(DataCheck.id)).first()
    if alive is None:
        return False
    listed = [{"table": table, "how": how} for table, how in sorted((changed or {}).items())]
    made = db.execute(
        insert(TaskDataCheck)
        .values(
            id=uuid.uuid4(),
            check_id=check.id,
            revision_id=revision_id,
            standing=standing,
            reason=reason,
            changed=listed,
            checked_at=now,
        )
        .on_conflict_do_nothing(index_elements=["check_id", "revision_id"])
        .returning(TaskDataCheck.id)
    ).first()
    return made is not None


def finish(db: Session, check: DataCheck, now: datetime, status: str, stopped: str = "") -> bool:
    """Write how a claimed check ended. False, and nothing written, when it is no longer this claimant's."""
    done = db.scalars(
        update(DataCheck)
        .where(*_mine(check))
        .values(status=status, finished_at=now, stopped=stopped)
        .returning(DataCheck.id)
    ).first()
    return done is not None


def fail_unstarted(db: Session, check: DataCheck, now: datetime, reason: str) -> None:
    """Mark a check that was never handed to a worker as failed."""
    db.execute(
        update(DataCheck)
        .where(DataCheck.id == check.id, DataCheck.status == "queued")
        .values(status="failed", finished_at=now, stopped=reason)
    )


def queued_ids(db: Session) -> list[uuid.UUID]:
    """Every check still waiting for the builder, the oldest first."""
    return list(db.scalars(select(DataCheck.id).where(DataCheck.status == "queued").order_by(DataCheck.requested_at)))


def one(db: Session, connection_id: uuid.UUID, check_id: uuid.UUID) -> DataCheck | None:
    """A check of the connection, or None: a check of another connection is not found."""
    check = db.get(DataCheck, check_id)
    return check if check is not None and check.connection_id == connection_id else None


def of_connections(db: Session, connection_ids: list[uuid.UUID], limit: int = 20) -> list[DataCheck]:
    """The connections' checks, the newest first."""
    if not connection_ids:
        return []
    return list(
        db.scalars(
            select(DataCheck)
            .where(DataCheck.connection_id.in_(connection_ids))
            .order_by(DataCheck.requested_at.desc(), DataCheck.id)
            .limit(limit)
        )
    )


@dataclass(frozen=True)
class Found:
    """What a check found: how many tasks it has an answer for, and how many of each."""

    answers: int = 0
    stale: int = 0
    not_checked: int = 0

    @property
    def decided(self) -> int:
        return self.answers + self.stale + self.not_checked


def found(db: Session, check_ids: list[uuid.UUID]) -> dict[uuid.UUID, Found]:
    """For each check, how many revisions it found at each standing. A check with none has zeros."""
    counted: dict[uuid.UUID, dict[str, int]] = {check_id: {} for check_id in check_ids}
    if check_ids:
        rows = db.execute(
            select(TaskDataCheck.check_id, TaskDataCheck.standing, func.count())
            .where(TaskDataCheck.check_id.in_(check_ids))
            .group_by(TaskDataCheck.check_id, TaskDataCheck.standing)
        )
        for check_id, standing, n in rows:
            counted[check_id][standing] = n
    return {check_id: Found(**by) for check_id, by in counted.items()}


def standing_of(db: Session, revision_ids: list[uuid.UUID]) -> dict[uuid.UUID, TaskDataCheck]:
    """Each revision's standing: its latest check that learned something. A revision with none is not here,
    and is not checked."""
    if not revision_ids:
        return {}
    latest = tasks.latest_data_checks()
    ids = select(latest.c.id).where(latest.c.revision_id.in_(revision_ids))
    held = db.scalars(select(TaskDataCheck).where(TaskDataCheck.id.in_(ids)))
    return {check.revision_id: check for check in held}


def history(db: Session, revision_id: uuid.UUID, limit: int = 20) -> list[TaskDataCheck]:
    """Every check of a revision, the latest first, those that learned nothing among them."""
    return list(
        db.scalars(
            select(TaskDataCheck)
            .where(TaskDataCheck.revision_id == revision_id)
            .order_by(TaskDataCheck.checked_at.desc(), TaskDataCheck.id)
            .limit(limit)
        )
    )


def stale_among(db: Session, revision_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Which of the revisions are known to be stale."""
    return {rid for rid, check in standing_of(db, revision_ids).items() if check.standing == STALE}
