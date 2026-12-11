"""The life of an evaluation: asked for, claimed, stored as it goes, and carried on when it is interrupted.

An evaluation gives a frozen version to solvers. It lives as a run does
(`dal/runs.py`): a record first, every step a conditional write, a runner that
says it is alive by marking the record, and silence read as "interrupted", not
as failure. It is the same runner, so it is believed for as long
(`RunPatience`).

**Stored as it goes, and never decided twice.** A task's standing (can it be
judged?) is written once, and each solver's attempt at it once. An evaluation
that carries on asks nothing it already has an answer to.

**The figures leave out what was not judged.** A task whose reference SQL no
longer returns its recorded result is not judged, for every solver; `figures`
counts solved over judged, and the tasks not judged beside them.

Nothing here commits.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import Evaluation, EvaluationAttempt, EvaluationTask
from graph_task_factory.dal.runs import RunPatience

# What an evaluation reads as when it is running and has stopped being heard from. Never stored.
INTERRUPTED = "interrupted"
# Solvers one evaluation may name. A guess: with three ways of showing the database, two models of each.
MAX_SOLVERS = 6


class AlreadyEvaluating(Exception):
    """The connection has an evaluation that is queued, running or interrupted."""


class EvaluationError(Exception):
    """What was asked for is not an evaluation. The message is for a person."""


@dataclass(frozen=True)
class Figures:
    """One solver's figures in one evaluation, over the tasks that were judged."""

    solved: int
    # Attempts decided so far. Equal to the tasks judged once the evaluation has finished.
    attempted: int


@dataclass(frozen=True)
class Progress:
    """How far an evaluation has got, by its tasks."""

    tasks: int
    judged: int
    not_judged: int
    pending: int


def _silent_filter(now: datetime, patience: RunPatience) -> Any:
    return (Evaluation.status == "running") & (
        func.coalesce(Evaluation.heard_at, Evaluation.claimed_at) < now - patience.silent
    )


def as_read(evaluation: Evaluation, now: datetime, patience: RunPatience) -> str:
    """An evaluation's status as it should be shown now: its own, or "interrupted". Writes nothing."""
    last = evaluation.heard_at or evaluation.claimed_at or evaluation.requested_at
    return INTERRUPTED if evaluation.status == "running" and now - last > patience.silent else evaluation.status


def unfinished(evaluation: Evaluation) -> bool:
    """Whether it still holds its connection's place: queued, running or interrupted."""
    return evaluation.status in ("queued", "running")


def check_solvers(solvers: list[dict[str, Any]]) -> None:
    """Raise `EvaluationError` unless these are one to six solvers, each named once.

    Whether a way of showing or a model exists is not known here; the caller
    checks that. Each solver is `{"show": ..., "provider": ..., "model": ...}`.
    """
    if not solvers:
        raise EvaluationError("An evaluation needs at least one solver.")
    if len(solvers) > MAX_SOLVERS:
        raise EvaluationError(f"An evaluation has at most {MAX_SOLVERS} solvers.")
    seen = set()
    for solver in solvers:
        if set(solver) != {"show", "provider", "model"} or not all(isinstance(v, str) and v for v in solver.values()):
            raise EvaluationError("Each solver names how it is shown the database, a provider and a model.")
        key = (solver["show"], solver["provider"], solver["model"])
        if key in seen:
            raise EvaluationError("The same solver is named twice. One attempt is made for each task and solver.")
        seen.add(key)


def start(
    db: Session,
    connection_id: uuid.UUID,
    version_id: uuid.UUID,
    build_id: uuid.UUID,
    solvers: list[dict[str, Any]],
    requested_by: uuid.UUID | None,
    now: datetime,
) -> Evaluation:
    """Add a queued evaluation. Raises `EvaluationError` for solvers that are not an evaluation's, and
    `AlreadyEvaluating` when the connection has one that is not finished."""
    check_solvers(solvers)
    evaluation = Evaluation(
        connection_id=connection_id,
        version_id=version_id,
        build_id=build_id,
        requested_by=requested_by,
        status="queued",
        stage="checking",
        solvers=[dict(s) for s in solvers],
        requested_at=now,
    )
    try:
        with db.begin_nested():
            db.add(evaluation)
    except IntegrityError as e:
        raise AlreadyEvaluating from e
    return evaluation


def claim(db: Session, evaluation_id: uuid.UUID, now: datetime, patience: RunPatience) -> Evaluation | None:
    """Make an evaluation this caller's: one that is queued, or one that was running and has gone silent.

    One statement, so that of two runners one gets it. One whose cancelling was asked for is not taken.
    """
    return db.scalars(
        update(Evaluation)
        .where(
            Evaluation.id == evaluation_id,
            Evaluation.cancel_requested.is_(False),
            or_(Evaluation.status == "queued", _silent_filter(now, patience)),
        )
        .values(status="running", claimed_at=now, heard_at=now)
        .returning(Evaluation)
    ).first()


def _mine(evaluation: Evaluation) -> tuple[Any, ...]:
    """What makes a write the claimant's: it is still running under the claim this caller made."""
    return (
        Evaluation.id == evaluation.id,
        Evaluation.status == "running",
        Evaluation.claimed_at == evaluation.claimed_at,
    )


def heard(db: Session, evaluation: Evaluation, now: datetime) -> bool | None:
    """Mark an evaluation as still at work. Returns whether cancelling was asked for, or None when it is no
    longer this claimant's and should be abandoned."""
    return db.scalars(
        update(Evaluation).where(*_mine(evaluation)).values(heard_at=now).returning(Evaluation.cancel_requested)
    ).first()


def store_tasks(db: Session, evaluation: Evaluation, now: datetime, tasks: int) -> bool:
    """Keep a pending task for each of the version's, and move the evaluation from checking to working. Once.

    Called when every package has been checked against the version's record.
    False, and nothing written, when the evaluation is no longer this
    claimant's or its tasks are already stored.
    """
    moved = db.execute(
        update(Evaluation)
        .where(*_mine(evaluation), Evaluation.stage == "checking")
        .values(stage="working", heard_at=now)
    )
    if moved.rowcount != 1:
        return False
    db.add_all(EvaluationTask(evaluation_id=evaluation.id, place=place) for place in range(1, tasks + 1))
    db.flush()
    return True


def tasks(db: Session, evaluation_id: uuid.UUID) -> list[EvaluationTask]:
    """The evaluation's tasks, in the version's order."""
    return list(
        db.scalars(
            select(EvaluationTask).where(EvaluationTask.evaluation_id == evaluation_id).order_by(EvaluationTask.place)
        )
    )


def attempts(db: Session, evaluation_id: uuid.UUID) -> list[EvaluationAttempt]:
    """Every attempt decided so far, by task and then by solver."""
    return list(
        db.scalars(
            select(EvaluationAttempt)
            .where(EvaluationAttempt.evaluation_id == evaluation_id)
            .order_by(EvaluationAttempt.place, EvaluationAttempt.solver)
        )
    )


def decide_task(db: Session, evaluation: Evaluation, place: int, now: datetime, judged: bool, reason: str = "") -> bool:
    """Write whether one task can be judged. Once: False when it is already decided or the evaluation is no
    longer this claimant's."""
    still_mine = select(Evaluation.id).where(*_mine(evaluation)).exists()
    done = db.execute(
        update(EvaluationTask)
        .where(
            EvaluationTask.evaluation_id == evaluation.id,
            EvaluationTask.place == place,
            EvaluationTask.status == "pending",
            still_mine,
        )
        .values(status="judged" if judged else "not_judged", reason="" if judged else reason, decided_at=now)
    )
    return done.rowcount == 1


def record_attempt(db: Session, evaluation: Evaluation, place: int, solver: int, now: datetime, **found: Any) -> bool:
    """Write one solver's attempt at one task. Once: False, and nothing written, when that attempt is already
    there, when the task was not judged, or when the evaluation is no longer this claimant's.

    `found` is the attempt: solved, outcome, sql, shown, covered, provider, model.
    """
    mine = db.scalar(select(Evaluation.id).where(*_mine(evaluation)).with_for_update())
    judged = db.scalar(
        select(EvaluationTask.place).where(
            EvaluationTask.evaluation_id == evaluation.id,
            EvaluationTask.place == place,
            EvaluationTask.status == "judged",
        )
    )
    if mine is None or judged is None or not 0 <= solver < len(evaluation.solvers):
        return False
    written = db.execute(
        insert(EvaluationAttempt)
        .values(evaluation_id=evaluation.id, place=place, solver=solver, decided_at=now, **found)
        .on_conflict_do_nothing()
        .returning(EvaluationAttempt.place)
    )
    # A row comes back only when one was written: an attempt already there is left as it is.
    return written.first() is not None


def finish(db: Session, evaluation: Evaluation, now: datetime, status: str, stopped: str = "") -> bool:
    """Write how a claimed evaluation ended. False, and nothing written, when it is no longer this claimant's."""
    done = db.execute(
        update(Evaluation).where(*_mine(evaluation)).values(status=status, finished_at=now, stopped=stopped)
    )
    return done.rowcount == 1


def resume(db: Session, evaluation: Evaluation) -> bool:
    """Put an evaluation that stopped at the workspace's limit back in the queue, to go on from what it stored.

    False when it is not stopped. Raises `AlreadyEvaluating` when the
    connection has another that is not finished.
    """
    try:
        with db.begin_nested():
            done = db.execute(
                update(Evaluation)
                .where(Evaluation.id == evaluation.id, Evaluation.status == "stopped")
                .values(status="queued", finished_at=None, stopped="", claimed_at=None, heard_at=None)
            )
    except IntegrityError as e:
        raise AlreadyEvaluating from e
    db.refresh(evaluation)
    return done.rowcount == 1


def cancel(db: Session, evaluation: Evaluation, now: datetime, patience: RunPatience) -> None:
    """Ask for an evaluation to stop. One that is queued or interrupted is cancelled here and now, since no
    runner is there to be told; a running one stops between two attempts. What was decided stays."""
    cancelled = {"status": "cancelled", "finished_at": now, "cancel_requested": True, "stopped": "Cancelled."}
    stopped = db.execute(
        update(Evaluation)
        .where(Evaluation.id == evaluation.id, or_(Evaluation.status == "queued", _silent_filter(now, patience)))
        .values(**cancelled)
    )
    if stopped.rowcount == 0:
        db.execute(
            update(Evaluation)
            .where(Evaluation.id == evaluation.id, Evaluation.status == "running")
            .values(cancel_requested=True)
        )
    db.flush()
    db.refresh(evaluation)


def fail_unstarted(db: Session, evaluation: Evaluation, now: datetime, reason: str) -> None:
    """Mark an evaluation that was never handed to a runner as failed."""
    db.execute(
        update(Evaluation)
        .where(Evaluation.id == evaluation.id, Evaluation.status == "queued")
        .values(status="failed", finished_at=now, stopped=reason)
    )


def to_carry_on(db: Session, now: datetime, patience: RunPatience) -> list[uuid.UUID]:
    """Every evaluation a runner that has just started should take up: queued, and running but silent."""
    return list(
        db.scalars(
            select(Evaluation.id)
            .where(
                Evaluation.cancel_requested.is_(False),
                or_(Evaluation.status == "queued", _silent_filter(now, patience)),
            )
            .order_by(Evaluation.requested_at)
        )
    )


def of_connections(
    db: Session, connection_ids: list[uuid.UUID], limit: int, version_id: uuid.UUID | None = None
) -> list[Evaluation]:
    """The evaluations of these connections, newest first; of one version when one is named."""
    if not connection_ids:
        return []
    query = select(Evaluation).where(Evaluation.connection_id.in_(connection_ids))
    if version_id is not None:
        query = query.where(Evaluation.version_id == version_id)
    return list(db.scalars(query.order_by(Evaluation.requested_at.desc(), Evaluation.id).limit(limit)))


def progress(db: Session, evaluation_ids: list[uuid.UUID]) -> dict[uuid.UUID, Progress]:
    """How far each evaluation has got. One that has stored no tasks yet has none."""
    found: dict[uuid.UUID, dict[str, int]] = {i: {} for i in evaluation_ids}
    if evaluation_ids:
        rows = db.execute(
            select(EvaluationTask.evaluation_id, EvaluationTask.status, func.count())
            .where(EvaluationTask.evaluation_id.in_(evaluation_ids))
            .group_by(EvaluationTask.evaluation_id, EvaluationTask.status)
        )
        for evaluation_id, status, n in rows:
            found[evaluation_id][status] = n
    return {
        i: Progress(sum(c.values()), c.get("judged", 0), c.get("not_judged", 0), c.get("pending", 0))
        for i, c in found.items()
    }


def figures(db: Session, evaluations: list[Evaluation]) -> dict[uuid.UUID, list[Figures]]:
    """Each evaluation's figures, one for each of its solvers in order.

    Only judged tasks have attempts, so what is counted here is over the tasks
    judged. A solver with no attempt yet has zeros, not a gap.
    """
    counted: dict[tuple[uuid.UUID, int], tuple[int, int]] = {}
    if evaluations:
        rows = db.execute(
            select(
                EvaluationAttempt.evaluation_id,
                EvaluationAttempt.solver,
                func.count().filter(EvaluationAttempt.solved),
                func.count(),
            )
            .where(EvaluationAttempt.evaluation_id.in_([e.id for e in evaluations]))
            .group_by(EvaluationAttempt.evaluation_id, EvaluationAttempt.solver)
        )
        counted = {(evaluation_id, solver): (solved, n) for evaluation_id, solver, solved, n in rows}
    return {e.id: [Figures(*counted.get((e.id, n), (0, 0))) for n in range(len(e.solvers))] for e in evaluations}
