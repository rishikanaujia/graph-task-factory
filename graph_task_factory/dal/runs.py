"""The life of a run: asked for, claimed, stored as it goes, and carried on when it is interrupted.

As a build (`dal/builds.py`), a run is a record first, every step is a
conditional write, and a runner says it is alive by marking the record. Two
things are different.

**A run is stored as it goes.** Its proposals are written when they are
selected, and each task when it is decided. A decided task is never decided
again.

**A silent run is interrupted, not failed.** What it stored is good. So a run
that stops being heard from keeps its place: it can be claimed again, by the
runner when it starts or because a person asked, and it carries on from the
first task not yet decided. It is not replaced by a new run the way a silent
build is; a person who wants another run cancels it first.

Nothing here commits.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import ModelOffer, ModelRole, Run, RunTask

SILENT_ENV = "GTF_RUN_SILENT_SECONDS"
# What a run reads as when it is running and has stopped being heard from. Never stored.
INTERRUPTED = "interrupted"


class AlreadyRunning(Exception):
    """The connection has a run that is queued, running or interrupted."""


@dataclass(frozen=True)
class RunPatience:
    """How long a running run is believed without a sign of life. A guess.

    A runner marks its record every 15 seconds, from a thread of its own, while
    it waits on a model that may take minutes. Two minutes is eight missed.
    """

    silent: timedelta = timedelta(seconds=120)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> RunPatience:
        raw = env.get(SILENT_ENV, "").strip()
        if not raw:
            return cls()
        if not raw.isdigit() or int(raw) < 1:
            raise ValueError(f"{SILENT_ENV} must be a whole number of seconds, at least 1")
        return cls(timedelta(seconds=int(raw)))


def _silent(run: Run, now: datetime, patience: RunPatience) -> bool:
    return run.status == "running" and now - (run.heard_at or run.claimed_at or run.requested_at) > patience.silent


def as_read(run: Run, now: datetime, patience: RunPatience) -> str:
    """A run's status as it should be shown now: its own, or "interrupted". Writes nothing."""
    return INTERRUPTED if _silent(run, now, patience) else run.status


def unfinished(run: Run) -> bool:
    """Whether the run still holds its connection's place: queued, running or interrupted."""
    return run.status in ("queued", "running")


def start(
    db: Session,
    connection_id: uuid.UUID,
    build_id: uuid.UUID,
    asked: dict[str, Any],
    seed: int,
    requested_by: uuid.UUID | None,
    now: datetime,
) -> Run:
    """Add a queued run. Raises `AlreadyRunning` when the connection has one that is not finished."""
    run = Run(
        connection_id=connection_id,
        build_id=build_id,
        requested_by=requested_by,
        status="queued",
        stage="proposing",
        asked=asked,
        seed=seed,
        requested_at=now,
    )
    try:
        with db.begin_nested():
            db.add(run)
    except IntegrityError as e:
        raise AlreadyRunning from e
    return run


def claim(db: Session, run_id: uuid.UUID, now: datetime, patience: RunPatience) -> Run | None:
    """Make a run this caller's: one that is queued, or one that was running and has gone silent.

    One statement, so that of two runners one gets it. Taking a silent run is
    carrying it on; its earlier claimant, if it is only slow, finds its marks
    and its writes no longer count. A run whose cancelling was asked for is not
    taken.
    """
    return db.scalars(
        update(Run)
        .where(
            Run.id == run_id,
            Run.cancel_requested.is_(False),
            or_(
                Run.status == "queued",
                (Run.status == "running") & (func.coalesce(Run.heard_at, Run.claimed_at) < now - patience.silent),
            ),
        )
        .values(status="running", claimed_at=now, heard_at=now)
        .returning(Run)
    ).first()


def _mine(run: Run) -> tuple[Any, ...]:
    """What makes a write the claimant's: the run is still running under the claim this caller made."""
    return (Run.id == run.id, Run.status == "running", Run.claimed_at == run.claimed_at)


def heard(db: Session, run: Run, now: datetime, **changes: Any) -> bool | None:
    """Mark a run as still at work. Returns whether cancelling was asked for, or None when it is no longer
    this claimant's and should be abandoned."""
    return db.scalars(
        update(Run).where(*_mine(run)).values(heard_at=now, **changes).returning(Run.cancel_requested)
    ).first()


def store_proposals(
    db: Session, run: Run, now: datetime, proposals: list[dict[str, Any]], found: dict[str, Any]
) -> bool:
    """Keep a run's proposals, each as a pending task, and move it from proposing to working. Once.

    Each proposal is `{"proposal": ..., "title": ..., "shape": ..., "difficulty": ...}`.
    False, and nothing written, when the run is no longer this claimant's or its
    proposals are already stored: a run that carries on never proposes twice.
    """
    moved = db.execute(
        update(Run).where(*_mine(run), Run.stage == "proposing").values(stage="working", found=found, heard_at=now)
    )
    if moved.rowcount != 1:
        return False
    db.add_all(
        RunTask(
            run_id=run.id,
            place=place,
            proposal=p["proposal"],
            title=p["title"],
            shape=p["shape"],
            difficulty=p["difficulty"],
            status="pending",
        )
        for place, p in enumerate(proposals, 1)
    )
    db.flush()
    return True


def pending_tasks(db: Session, run_id: uuid.UUID) -> list[RunTask]:
    """The run's tasks not yet decided, in their order."""
    return list(
        db.scalars(select(RunTask).where(RunTask.run_id == run_id, RunTask.status == "pending").order_by(RunTask.place))
    )


def tasks(db: Session, run_id: uuid.UUID) -> list[RunTask]:
    return list(db.scalars(select(RunTask).where(RunTask.run_id == run_id).order_by(RunTask.place)))


def decide_task(db: Session, run: Run, task_id: uuid.UUID, now: datetime, status: str, **found: Any) -> bool:
    """Write how one task ended. Once: False when it is already decided or the run is no longer this claimant's."""
    still_mine = select(Run.id).where(*_mine(run)).exists()
    done = db.execute(
        update(RunTask)
        .where(RunTask.id == task_id, RunTask.run_id == run.id, RunTask.status == "pending", still_mine)
        .values(status=status, decided_at=now, **found)
    )
    return done.rowcount == 1


def finish(db: Session, run: Run, now: datetime, status: str, stopped: str = "") -> bool:
    """Write how a claimed run ended. False, and nothing written, when it is no longer this claimant's."""
    done = db.execute(update(Run).where(*_mine(run)).values(status=status, finished_at=now, stopped=stopped))
    return done.rowcount == 1


def resume(db: Session, run: Run) -> bool:
    """Put a run that stopped at the workspace's limit back in the queue, to go on from what it stored.

    False when it is not stopped. Raises `AlreadyRunning` when the connection
    has another run that is not finished: a stopped run gave up its place.
    """
    try:
        with db.begin_nested():
            done = db.execute(
                update(Run)
                .where(Run.id == run.id, Run.status == "stopped")
                .values(status="queued", finished_at=None, stopped="", claimed_at=None, heard_at=None)
            )
    except IntegrityError as e:
        raise AlreadyRunning from e
    db.refresh(run)
    return done.rowcount == 1


def cancel(db: Session, run: Run, now: datetime, patience: RunPatience) -> None:
    """Ask for a run to stop. One that is queued or interrupted is cancelled here and now, since no runner is
    there to be told; a running one stops between two attempts at a task."""
    cancelled = {"status": "cancelled", "finished_at": now, "cancel_requested": True, "stopped": "Cancelled."}
    stopped = db.execute(
        update(Run)
        .where(
            Run.id == run.id,
            or_(
                Run.status == "queued",
                (Run.status == "running") & (func.coalesce(Run.heard_at, Run.claimed_at) < now - patience.silent),
            ),
        )
        .values(**cancelled)
    )
    if stopped.rowcount == 0:
        db.execute(update(Run).where(Run.id == run.id, Run.status == "running").values(cancel_requested=True))
    db.flush()
    db.refresh(run)


def fail_unstarted(db: Session, run: Run, now: datetime, reason: str) -> None:
    """Mark a run that was never handed to a runner as failed."""
    db.execute(
        update(Run)
        .where(Run.id == run.id, Run.status == "queued")
        .values(status="failed", finished_at=now, stopped=reason)
    )


def to_carry_on(db: Session, now: datetime, patience: RunPatience) -> list[uuid.UUID]:
    """Every run a runner that has just started should take up: queued, and running but silent. Oldest first."""
    return list(
        db.scalars(
            select(Run.id)
            .where(
                Run.cancel_requested.is_(False),
                or_(
                    Run.status == "queued",
                    (Run.status == "running") & (func.coalesce(Run.heard_at, Run.claimed_at) < now - patience.silent),
                ),
            )
            .order_by(Run.requested_at)
        )
    )


def latest(db: Session, connection_ids: list[uuid.UUID]) -> dict[uuid.UUID, Run]:
    """Each connection's most recent run."""
    if not connection_ids:
        return {}
    place = func.row_number().over(partition_by=Run.connection_id, order_by=(Run.requested_at.desc(), Run.id))
    ranked = select(Run.id, place.label("place")).where(Run.connection_id.in_(connection_ids)).subquery()
    rows = db.scalars(select(Run).join(ranked, ranked.c.id == Run.id).where(ranked.c.place == 1))
    return {r.connection_id: r for r in rows}


def report_models(db: Session, roles: dict[str, dict[str, Any]], now: datetime) -> None:
    """Record the provider and model each role uses, as a runner that has just started is set to use them.

    `roles` maps a role's name to `{"provider": ..., "model": ..., "local": ...}`.
    """
    for role, chosen in roles.items():
        values = {
            "provider": chosen["provider"],
            "model": chosen["model"],
            "local": chosen["local"],
            "reported_at": now,
        }
        db.execute(
            insert(ModelRole)
            .values(role=role, **values)
            .on_conflict_do_update(index_elements=[ModelRole.role], set_=values)
        )


def models(db: Session) -> dict[str, ModelRole]:
    """What the runner last reported, by role. Empty when no runner has started."""
    return {m.role: m for m in db.scalars(select(ModelRole))}


def of_connection(db: Session, connection_id: uuid.UUID, limit: int) -> list[Run]:
    """A connection's runs, newest first."""
    newest = select(Run).where(Run.connection_id == connection_id).order_by(Run.requested_at.desc(), Run.id)
    return list(db.scalars(newest.limit(limit)))


def of_connections(db: Session, connection_ids: list[uuid.UUID], limit: int) -> list[Run]:
    """The runs of several connections together, newest first."""
    if not connection_ids:
        return []
    newest = select(Run).where(Run.connection_id.in_(connection_ids)).order_by(Run.requested_at.desc(), Run.id)
    return list(db.scalars(newest.limit(limit)))


def counts(db: Session, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
    """For each run, how many of its tasks stand at each status. A run with no task yet has no entry."""
    if not run_ids:
        return {}
    rows = db.execute(
        select(RunTask.run_id, RunTask.status, func.count())
        .where(RunTask.run_id.in_(run_ids))
        .group_by(RunTask.run_id, RunTask.status)
    )
    found: dict[uuid.UUID, dict[str, int]] = {}
    for run_id, status, n in rows:
        found.setdefault(run_id, {})[status] = n
    return found


def report_offers(db: Session, found: list[dict[str, Any]], now: datetime) -> None:
    """Record what each provider offers, as a runner has just listed it.

    Each of `found` is `{"provider": ..., "local": ..., "models": [...], "problem": ...}`.
    A provider listed before and not now keeps its last record: the runner
    lists both every time.
    """
    for offer in found:
        values = {k: offer[k] for k in ("local", "models", "problem")} | {"reported_at": now}
        said = insert(ModelOffer).values(provider=offer["provider"], **values)
        db.execute(said.on_conflict_do_update(index_elements=[ModelOffer.provider], set_=values))


def offers(db: Session) -> dict[str, ModelOffer]:
    """What each provider offers, by provider. Empty when no runner has listed them."""
    return {o.provider: o for o in db.scalars(select(ModelOffer))}
