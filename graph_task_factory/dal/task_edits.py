"""Edits of a task, its revisions, and which revision is the task as it stands (docs/product/R3.md).

**An edit is a record first, and its record is the truth.** `start` adds a
queued edit and the database refuses a second unfinished one for the same
task; `claim` moves it to being checked, and only one caller can; `refuse`,
`fail` and `accept` write how it ended, and only while the edit is still the
claimant's.

**A passed edit becomes the task's next revision only if the revision it
started from is still the current one.** `accept` writes the edit, the
revision, the task's own columns and the history in one transaction, with the
task's row locked; otherwise it writes that the task changed meanwhile, and no
revision.

**Restoring makes an earlier revision current again and adds none.** Reviews
stay with their revision, so a restored revision stands as it was reviewed.

An edit waiting for the runner waits as long as the runner is busy: a run or
an evaluation may be ahead of it. The person who asked can withdraw it. One
being checked that is not heard from is read as failed by `as_read`, and
written as failed by the next `start`, which is the moment its place is needed.

Nothing here commits. No result row is in these tables.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import Task, TaskCurrent, TaskEdit, TaskRevision

# How an edit can fail: no check decided it.
DID_NOT_FINISH = "did_not_finish"
WITHDRAWN = "withdrawn"
TASK_CHANGED = "task_changed"
COULD_NOT_BE_QUEUED = "could_not_be_queued"
COULD_NOT_BE_CHECKED = "could_not_be_checked"
UNEXPECTED = "unexpected"

# The check whose refusals are counted apart: a question reworded until it passes this fits the task to the solvers.
SOLVER_AGREEMENT = "solvers_agree"

# Bounds on what a person may submit. A title is a line, a question a paragraph, and SQL a statement;
# the largest reference SQL a run has written here is under 2,000 characters.
MAX_TITLE, MAX_QUESTION, MAX_SQL = 200, 4000, 20000

CHECKING_ENV = "GTF_EDIT_CHECKING_SECONDS"


class AlreadyEditing(Exception):
    """The task has an edit that is queued or being checked."""


class InvalidEdit(Exception):
    """An edit that cannot be taken, with why, for the person who made it."""


class InvalidRestore(Exception):
    """A revision that cannot be made current, with why."""


@dataclass(frozen=True)
class EditPatience:
    """How long an edit being checked is believed. A guess.

    The eight checks before solver agreement send a few dozen queries of at
    most 30 seconds each, and the local model has taken up to two minutes for
    one solver call, of which there are four. Fifteen minutes is past all of it.
    """

    checking: timedelta = timedelta(seconds=900)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> EditPatience:
        raw = env.get(CHECKING_ENV, "").strip()
        if not raw:
            return cls()
        if not raw.isdigit() or int(raw) < 1:
            raise ValueError(f"{CHECKING_ENV} must be a whole number of seconds, at least 1")
        return cls(timedelta(seconds=int(raw)))


def _given_up(edit: TaskEdit, now: datetime, patience: EditPatience) -> tuple[str, str] | None:
    """The outcome and sentence for an edit being checked that has not been heard from, or None."""
    if edit.status == "checking" and edit.claimed_at is not None and now - edit.claimed_at > patience.checking:
        minutes = max(1, int(patience.checking.total_seconds() // 60))
        return DID_NOT_FINISH, f"The check did not finish within {minutes} minutes. Submit the edit again."
    return None


def as_read(edit: TaskEdit, now: datetime, patience: EditPatience) -> tuple[str, str | None, str]:
    """An edit's status, outcome and sentence as they should be shown now. Writes nothing."""
    given_up = _given_up(edit, now, patience)
    if given_up is not None:
        return "failed", *given_up
    return edit.status, edit.outcome, edit.reason


def _unfinished(db: Session, task_id: uuid.UUID, now: datetime, patience: EditPatience) -> TaskEdit | None:
    """The task's edit that is under way, with its row locked. One that was given up on is written as failed."""
    found = db.scalars(
        select(TaskEdit)
        .where(TaskEdit.task_id == task_id, TaskEdit.status.in_(("queued", "checking")))
        .with_for_update()
    ).all()
    under_way = None
    for old in found:
        given_up = _given_up(old, now, patience)
        if given_up is None:
            under_way = old
            continue
        old.status, old.finished_at = "failed", now
        old.outcome, old.reason = given_up
    db.flush()
    return under_way


def unfinished(db: Session, task_id: uuid.UUID, now: datetime, patience: EditPatience) -> TaskEdit | None:
    """The task's edit that is queued or still believed to be being checked, or None. Writes nothing."""
    found = db.scalars(
        select(TaskEdit).where(TaskEdit.task_id == task_id, TaskEdit.status.in_(("queued", "checking")))
    ).all()
    return next((e for e in found if _given_up(e, now, patience) is None), None)


def start(
    db: Session,
    task: Task,
    from_revision: int,
    title: str,
    question: str,
    sql: str,
    by: uuid.UUID | None,
    now: datetime,
    patience: EditPatience,
    *,
    build_id: uuid.UUID,
    asked: dict[str, Any] | None = None,
    kind: str = "edit",
) -> TaskEdit:
    """Add a queued edit of the task's current revision.

    Raises `InvalidEdit` when the revision named is not the current one or a
    field is empty or too long, and `AlreadyEditing` when an edit of the task
    is under way.
    """
    title, question, sql = title.strip(), question.strip(), sql.strip()
    for name, value, limit in (
        ("title", title, MAX_TITLE),
        ("question", question, MAX_QUESTION),
        ("SQL", sql, MAX_SQL),
    ):
        if not value:
            raise InvalidEdit(f"An edit needs a {name}." if name != "SQL" else "An edit needs SQL.")
        if len(value) > limit:
            raise InvalidEdit(f"The {name} can be at most {limit:,} characters.")
    if from_revision != task.current_revision:
        stands = f"it is at revision {task.current_revision}"
        raise InvalidEdit(f"That is not the task as it stands: {stands}. Read it again and edit that.")
    if _unfinished(db, task.id, now, patience) is not None:
        raise AlreadyEditing
    edit = TaskEdit(
        task_id=task.id,
        from_revision=from_revision,
        title=title,
        question=question,
        sql=sql,
        kind=kind,
        build_id=build_id,
        asked=dict(asked or {}),
        requested_by=by,
        status="queued",
        requested_at=now,
    )
    try:
        # A savepoint, so that being refused does not undo what the caller did before.
        with db.begin_nested():
            db.add(edit)
    except IntegrityError as e:
        # Another request started one between the look above and this insert.
        raise AlreadyEditing from e
    return edit


def claim(db: Session, edit_id: uuid.UUID, now: datetime) -> TaskEdit | None:
    """Make a queued edit this caller's, or return None when it is not there to take. One statement."""
    return db.scalars(
        update(TaskEdit)
        .where(TaskEdit.id == edit_id, TaskEdit.status == "queued")
        .values(status="checking", claimed_at=now)
        .returning(TaskEdit)
    ).first()


def _finish(db: Session, edit: TaskEdit, now: datetime, status: str, **found: Any) -> bool:
    """Write how a claimed edit ended. False, and nothing written, when it is no longer this claimant's."""
    done = db.scalars(
        update(TaskEdit)
        .where(TaskEdit.id == edit.id, TaskEdit.status == "checking", TaskEdit.claimed_at == edit.claimed_at)
        .values(status=status, finished_at=now, **found)
        .returning(TaskEdit.id)
    ).first()
    return done is not None


def sentences(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Checks as they are kept with an edit: name, whether it passed, its sentence. A check's data is left out."""
    return [{"name": c["name"], "passed": bool(c["passed"]), "detail": c["detail"]} for c in checks]


def solver_runs_of(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What each solver run wrote and how it ended, from solver agreement's data: no rows are among these."""
    keep = ("run", "provider", "model", "sql", "outcome")
    runs = next((c.get("data", {}).get("runs", []) for c in checks if c["name"] == SOLVER_AGREEMENT), [])
    return [{k: r[k] for k in keep if k in r} for r in runs]


def refuse(
    db: Session, edit: TaskEdit, now: datetime, *, outcome: str, failed_check: str, reason: str, checks: list[dict]
) -> bool:
    """Write that the checks refused a claimed edit. The task is not touched."""
    found = {"outcome": outcome, "failed_check": failed_check, "reason": reason, "checks": sentences(checks)}
    found["solver_runs"] = solver_runs_of(checks)
    return _finish(db, edit, now, "refused", **found)


def fail(db: Session, edit: TaskEdit, now: datetime, outcome: str, reason: str) -> bool:
    """Write that a claimed edit could not be decided. The task is not touched."""
    return _finish(db, edit, now, "failed", outcome=outcome, reason=reason)


def fail_unstarted(db: Session, edit: TaskEdit, now: datetime, outcome: str, reason: str) -> bool:
    """Mark an edit that no runner has taken as failed: it could not be queued, or its person withdrew it."""
    done = db.scalars(
        update(TaskEdit)
        .where(TaskEdit.id == edit.id, TaskEdit.status == "queued")
        .values(status="failed", finished_at=now, outcome=outcome, reason=reason)
        .returning(TaskEdit.id)
    ).first()
    return done is not None


def withdraw(db: Session, edit: TaskEdit, now: datetime) -> bool:
    """Take back an edit that is still waiting for the runner. False when it has been taken up or decided."""
    return fail_unstarted(db, edit, now, WITHDRAWN, "The edit was withdrawn before it was checked.")


def refused_since_last_revision(db: Session, task_id: uuid.UUID) -> tuple[int, int]:
    """Edits of the task the checks refused since its newest revision was made, and how many by solver agreement."""
    newest = db.scalar(select(func.max(TaskRevision.created_at)).where(TaskRevision.task_id == task_id))
    refused = select(func.count()).where(TaskEdit.task_id == task_id, TaskEdit.status == "refused")
    if newest is not None:
        refused = refused.where(TaskEdit.requested_at >= newest)
    total = db.scalar(refused) or 0
    by_solvers = db.scalar(refused.where(TaskEdit.failed_check == SOLVER_AGREEMENT)) or 0
    return total, by_solvers


def accept(
    db: Session,
    edit: TaskEdit,
    now: datetime,
    *,
    package: str,
    result_hash: str | None,
    snapshot: str,
    shape: str,
    difficulty: str,
    tables: list[str],
    left_outline: bool,
    checks: list[dict],
) -> TaskRevision | None:
    """Make a claimed edit that passed the task's next revision, and the task as it stands. All of it, or nothing.

    Its package must be on disk already. None when the edit is no longer this
    claimant's, and when the revision it started from is no longer the current
    one: the edit is then written as failed, saying the task changed meanwhile.
    """
    task = db.scalars(select(Task).where(Task.id == edit.task_id).with_for_update()).one()
    if task.current_revision != edit.from_revision:
        said = (
            f"The task was changed while this edit was being checked: it is now at revision {task.current_revision}, "
            f"and this edit started from revision {edit.from_revision}. Read the task again and edit that."
        )
        _finish(db, edit, now, "failed", outcome=TASK_CHANGED, reason=said, checks=sentences(checks))
        return None
    refused_before, refused_by_solvers = refused_since_last_revision(db, task.id)
    number = (db.scalar(select(func.max(TaskRevision.number)).where(TaskRevision.task_id == task.id)) or 0) + 1
    kept = {"checks": sentences(checks), "solver_runs": solver_runs_of(checks)}
    if not _finish(db, edit, now, "passed", outcome="accepted", revision=number, **kept):
        return None
    made = TaskRevision(
        task_id=task.id,
        number=number,
        package=package,
        result_hash=result_hash,
        snapshot=snapshot,
        created_at=now,
        title=edit.title,
        shape=shape,
        difficulty=difficulty,
        tables=tables,
        edit_id=edit.id,
        made_by=edit.requested_by,
        refused_before=refused_before,
        refused_by_solvers=refused_by_solvers,
        left_outline=left_outline,
    )
    db.add(made)
    # A re-validation changed nothing a person wrote: the revision is the same task on the data as it is now.
    _make_current(db, task, made, "revalidated" if edit.kind == "revalidation" else "edited", edit.requested_by, now)
    db.flush()
    return made


def _make_current(
    db: Session, task: Task, revision: TaskRevision, why: str, by: uuid.UUID | None, now: datetime
) -> None:
    """Make a revision the task as it stands: the task's own columns and the history, together."""
    db.add(TaskCurrent(task_id=task.id, revision=revision.number, was=task.current_revision, why=why, by=by, at=now))
    task.title, task.shape, task.difficulty = revision.title, revision.shape, revision.difficulty
    task.tables, task.current_revision = list(revision.tables), revision.number


def restore(
    db: Session, task_id: uuid.UUID, number: int, by: uuid.UUID | None, now: datetime, patience: EditPatience
) -> TaskRevision:
    """Make an earlier revision of the task the current one again. Nothing is checked and no revision is added.

    Raises `InvalidRestore` when the task has no such revision, when it is
    already the current one, and while an edit of the task is under way.
    """
    task = db.scalars(select(Task).where(Task.id == task_id).with_for_update()).one()
    wanted = revision(db, task.id, number)
    if wanted is None:
        raise InvalidRestore("The task has no such revision.")
    if number == task.current_revision:
        raise InvalidRestore(f"Revision {number} is already the task as it stands.")
    if _unfinished(db, task.id, now, patience) is not None:
        raise InvalidRestore("An edit of this task is waiting or being checked. Wait for it, or withdraw it.")
    _make_current(db, task, wanted, "restored", by, now)
    db.flush()
    return wanted


def queued_ids(db: Session) -> list[uuid.UUID]:
    """Every edit still waiting for the runner, the oldest first."""
    return list(db.scalars(select(TaskEdit.id).where(TaskEdit.status == "queued").order_by(TaskEdit.requested_at)))


def one(db: Session, task_id: uuid.UUID, edit_id: uuid.UUID) -> TaskEdit | None:
    """An edit of the task, or None: an edit of another task is not found."""
    edit = db.get(TaskEdit, edit_id)
    return edit if edit is not None and edit.task_id == task_id else None


def of_task(db: Session, task_id: uuid.UUID, limit: int = 50) -> list[TaskEdit]:
    """The task's edits, newest first."""
    return list(
        db.scalars(
            select(TaskEdit)
            .where(TaskEdit.task_id == task_id)
            .order_by(TaskEdit.requested_at.desc(), TaskEdit.id)
            .limit(limit)
        )
    )


def revision(db: Session, task_id: uuid.UUID, number: int) -> TaskRevision | None:
    """The task's revision of that number, or None."""
    return db.scalars(
        select(TaskRevision).where(TaskRevision.task_id == task_id, TaskRevision.number == number)
    ).first()


def revisions(db: Session, task_id: uuid.UUID) -> list[TaskRevision]:
    """Every revision of the task, the newest first."""
    return list(
        db.scalars(select(TaskRevision).where(TaskRevision.task_id == task_id).order_by(TaskRevision.number.desc()))
    )


def history(db: Session, task_id: uuid.UUID) -> list[TaskCurrent]:
    """Which revision became the task as it stands, and when: the latest first."""
    return list(
        db.scalars(
            select(TaskCurrent).where(TaskCurrent.task_id == task_id).order_by(TaskCurrent.at.desc(), TaskCurrent.id)
        )
    )
