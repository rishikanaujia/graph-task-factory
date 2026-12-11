"""Accepted tasks: made with their run's row, listed, and reviewed (docs/platform/P6.md).

**A task is made with its run's row or not at all.** `record_accepted` marks
the row accepted and adds the task and its first revision in one transaction.

**Review is a person's decision on a revision, and nothing more.** It never
changes whether a task is valid. A revision's standing is its latest review; a
revision with none is waiting. Every review is kept.

A rejection gives one of a few fixed reasons, so that rejections can be counted
by cause. The reasons are here, where the API and the tests read them.

Nothing here commits. No result row is in these tables: the expected result is
in the revision's package.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased

from graph_task_factory.dal import runs
from graph_task_factory.dal.models import (
    REVIEW_DECISIONS,
    Run,
    RunTask,
    Task,
    TaskCurrent,
    TaskDataCheck,
    TaskReview,
    TaskRevision,
)

WAITING, APPROVED, REJECTED = "waiting", "approved", "rejected"
# How a task can stand in review, in the order a list offers them.
STANDINGS = (WAITING, APPROVED, REJECTED)

# Why a person rejected a task. With "other" a note is required; with the rest it is optional.
OTHER = "other"
REJECTION_REASONS = ("sql_wrong", "question_unclear", "trivial", "reveals", OTHER)
# The longest note a review may carry. A bound: a note is a sentence or two.
MAX_NOTE = 2000


class InvalidReview(Exception):
    """A review that cannot be recorded, with why, for the person who made it."""


@dataclass(frozen=True)
class Listed:
    """A task as a list shows it: the task, its current revision, and that revision's latest review if it has one."""

    task: Task
    revision: TaskRevision
    review: TaskReview | None

    @property
    def standing(self) -> str:
        if self.review is None:
            return WAITING
        return APPROVED if self.review.decision == "approved" else REJECTED


def record_accepted(
    db: Session,
    run: Run,
    run_task_id: uuid.UUID,
    now: datetime,
    found: dict[str, Any],
    *,
    tables: list[str],
    result_hash: str | None,
    snapshot: str,
) -> bool:
    """Mark a run's row accepted and make its task and first revision. All of it, or nothing.

    `found` is what the row is given (`dal.runs.decide_task`), its package's
    place among it. False, and nothing written, when the row is already decided
    or the run is no longer this claimant's.
    """
    if not runs.decide_task(db, run, run_task_id, now, "accepted", **found):
        return False
    row = db.get(RunTask, run_task_id)
    task = Task(
        connection_id=run.connection_id,
        run_id=run.id,
        run_task_id=run_task_id,
        title=row.title,
        shape=row.shape,
        difficulty=row.difficulty,
        tables=tables,
        current_revision=1,
        created_at=now,
    )
    db.add(task)
    db.flush()
    db.add(
        TaskRevision(
            task_id=task.id,
            number=1,
            package=found["package"],
            created_at=now,
            result_hash=result_hash,
            snapshot=snapshot,
            title=row.title,
            shape=row.shape,
            difficulty=row.difficulty,
            tables=tables,
        )
    )
    db.add(TaskCurrent(task_id=task.id, revision=1, why="generated", at=now))
    db.flush()
    return True


# How a revision's data can stand in a list. A revision no check has learned anything about is not checked.
DATA_ANSWERS, DATA_STALE, DATA_NOT_CHECKED = "answers", "stale", "not_checked"
DATA_STANDINGS = (DATA_ANSWERS, DATA_STALE, DATA_NOT_CHECKED)


def latest_data_checks() -> Any:
    """Each revision's latest check that learned something, as something to join to (docs/product/R5.md).

    A check that could not be made is not among them: nothing was learned, so
    it changes no standing. Here, and not with the checks' own rules, because
    a list of tasks is narrowed by it.
    """
    ranked = (
        select(
            TaskDataCheck.id,
            TaskDataCheck.revision_id,
            TaskDataCheck.standing,
            TaskDataCheck.checked_at,
            func.row_number()
            .over(partition_by=TaskDataCheck.revision_id, order_by=(TaskDataCheck.checked_at.desc(), TaskDataCheck.id))
            .label("place"),
        )
        .where(TaskDataCheck.standing != DATA_NOT_CHECKED)
        .subquery()
    )
    return (
        select(ranked.c.id, ranked.c.revision_id, ranked.c.standing, ranked.c.checked_at)
        .where(ranked.c.place == 1)
        .subquery()
    )


def _latest_review() -> Any:
    """Each revision's latest review, as something to join to: the one with the highest number."""
    highest = (
        select(TaskReview.revision_id, func.max(TaskReview.number).label("number"))
        .group_by(TaskReview.revision_id)
        .subquery()
    )
    latest = aliased(TaskReview)
    return latest, highest


def _listing(connection_ids: list[uuid.UUID]) -> tuple[Select, Any]:
    latest, highest = _latest_review()
    query = (
        select(Task, TaskRevision, latest)
        .join(TaskRevision, (TaskRevision.task_id == Task.id) & (TaskRevision.number == Task.current_revision))
        .outerjoin(highest, highest.c.revision_id == TaskRevision.id)
        .outerjoin(latest, (latest.revision_id == TaskRevision.id) & (latest.number == highest.c.number))
        .where(Task.connection_id.in_(connection_ids))
    )
    return query, latest


def _standing_is(latest: Any, standing: str) -> Any:
    if standing == WAITING:
        return latest.id.is_(None)
    return latest.decision == ("approved" if standing == APPROVED else "rejected")


def listed(
    db: Session,
    connection_ids: list[uuid.UUID],
    *,
    standing: str | None = None,
    shape: str | None = None,
    difficulty: str | None = None,
    data: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Listed], int]:
    """Tasks of the given connections, newest first, with how many there are in all for the same filter.

    `data` narrows to tasks whose current revision's data stands that way:
    answers, stale or not_checked.
    """
    if not connection_ids:
        return [], 0
    query, latest = _listing(connection_ids)
    if standing is not None:
        query = query.where(_standing_is(latest, standing))
    if data is not None:
        checked = latest_data_checks()
        query = query.outerjoin(checked, checked.c.revision_id == TaskRevision.id).where(
            func.coalesce(checked.c.standing, DATA_NOT_CHECKED) == data
        )
    if shape is not None:
        query = query.where(Task.shape == shape)
    if difficulty is not None:
        query = query.where(Task.difficulty == difficulty)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(Task.created_at.desc(), Task.id).limit(limit).offset(offset)).all()
    return [Listed(task, revision, review) for task, revision, review in rows], total


def counts(db: Session, connection_ids: list[uuid.UUID]) -> dict[str, int]:
    """How many tasks of the given connections stand at each of waiting, approved and rejected."""
    found = dict.fromkeys(STANDINGS, 0)
    if not connection_ids:
        return found
    query, latest = _listing(connection_ids)
    # A review's decision is the standing's own word; a revision with no review is waiting.
    standing = func.coalesce(latest.decision, WAITING)
    for word, n in db.execute(query.with_only_columns(standing, func.count()).group_by(standing)):
        found[word] = n
    return found


def data_counts(db: Session, connection_ids: list[uuid.UUID]) -> dict[str, int]:
    """How many tasks of the given connections have data standing at each of answers, stale and not checked.

    Tasks rejected in review are left out: no check covers them, and nothing uses them.
    """
    found = dict.fromkeys(DATA_STANDINGS, 0)
    if not connection_ids:
        return found
    query, latest = _listing(connection_ids)
    checked = latest_data_checks()
    stands = func.coalesce(checked.c.standing, DATA_NOT_CHECKED)
    counted = (
        query.outerjoin(checked, checked.c.revision_id == TaskRevision.id)
        .where(func.coalesce(latest.decision, WAITING) != REJECTED)
        .with_only_columns(stands, func.count())
        .group_by(stands)
    )
    for word, n in db.execute(counted):
        found[word] = n
    return found


def by_ids(db: Session, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, Listed]:
    """The given tasks, by id, each with its current revision and standing."""
    if not task_ids:
        return {}
    latest, highest = _latest_review()
    rows = db.execute(
        select(Task, TaskRevision, latest)
        .join(TaskRevision, (TaskRevision.task_id == Task.id) & (TaskRevision.number == Task.current_revision))
        .outerjoin(highest, highest.c.revision_id == TaskRevision.id)
        .outerjoin(latest, (latest.revision_id == TaskRevision.id) & (latest.number == highest.c.number))
        .where(Task.id.in_(task_ids))
    ).all()
    return {task.id: Listed(task, revision, review) for task, revision, review in rows}


def one(db: Session, task_id: uuid.UUID) -> Listed | None:
    """A task with its current revision and standing, or None."""
    return by_ids(db, [task_id]).get(task_id)


def by_run_task(db: Session, run_task_ids: list[uuid.UUID]) -> dict[uuid.UUID, Listed]:
    """For a run's rows, the task each accepted one became, with its standing. Keyed by the run's row."""
    if not run_task_ids:
        return {}
    ids = list(db.scalars(select(Task.id).where(Task.run_task_id.in_(run_task_ids))))
    return {entry.task.run_task_id: entry for entry in by_ids(db, ids).values()}


def reviews(db: Session, revision_id: uuid.UUID) -> list[TaskReview]:
    """Every review of a revision, the latest first."""
    return list(
        db.scalars(select(TaskReview).where(TaskReview.revision_id == revision_id).order_by(TaskReview.number.desc()))
    )


def review(
    db: Session,
    task: Task,
    revision_number: int,
    decision: str,
    reason: str,
    note: str,
    by: uuid.UUID | None,
    at: datetime,
) -> TaskReview:
    """Record a person's decision on the named revision. It becomes the revision's standing; earlier ones are kept.

    Raises `InvalidReview` for a decision that is not one of the two, a
    revision that is not the task's current one, an approval with a reason, a
    rejection without one of the fixed reasons, and "other" without a note.
    """
    note = note.strip()
    if decision not in REVIEW_DECISIONS:
        raise InvalidReview("A review approves or rejects.")
    if revision_number != task.current_revision:
        stands = f"it is at revision {task.current_revision}"
        raise InvalidReview(f"That is not the task as it stands: {stands}. Read it again and review that.")
    if len(note) > MAX_NOTE:
        raise InvalidReview(f"A note can be at most {MAX_NOTE:,} characters.")
    if decision == "approved" and reason:
        raise InvalidReview("An approval has no reason for rejecting.")
    if decision == "rejected":
        if reason not in REJECTION_REASONS:
            raise InvalidReview("Say why the task is rejected.")
        if reason == OTHER and not note:
            raise InvalidReview("Say what the other reason is.")
    revision = db.scalars(
        select(TaskRevision).where(TaskRevision.task_id == task.id, TaskRevision.number == revision_number)
    ).one()
    # The revision's row is locked, so that two reviews at once are numbered one after the other.
    db.execute(select(TaskRevision.id).where(TaskRevision.id == revision.id).with_for_update())
    last = db.scalar(select(func.max(TaskReview.number)).where(TaskReview.revision_id == revision.id)) or 0
    made = TaskReview(
        revision_id=revision.id,
        number=last + 1,
        decision=decision,
        reason=reason,
        note=note,
        reviewed_by=by,
        reviewed_at=at,
    )
    db.add(made)
    db.flush()
    return made
