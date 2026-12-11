"""The life of a graph build: asked for, claimed by one builder, heard from while it works, finished once.

As for a connection test (`dal/connection_tests.py`), the record is the truth
and every step is a conditional write. What is different is time: a build may
take seconds or an hour, so nothing about how long it has run says whether it
is alive. A builder says so, by marking the record while it works; a running
build that has gone silent is read as failed, and written as failed by the
next build of the connection, which is the moment its place is needed.

A queued build is not given up on: it may be waiting behind other builds.
It can be cancelled by a person, and the builder sends every queued build to
itself again when it starts, so one whose message was lost is found.

A connection's graph is its latest build that succeeded. Becoming that is the
same write as succeeding, so a reader finds the old graph or the new one and
never neither.

Nothing here commits.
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

from graph_task_factory.dal.models import GraphBuild, StoreRemoval

# How a build can end that is not the engine's own failure.
BUILDER_STOPPED = "builder_stopped"
TOOK_TOO_LONG = "took_too_long"
COULD_NOT_BE_QUEUED = "could_not_be_queued"
CANCELLED = "cancelled"
GRAPH_ERROR = "graph_error"
UNEXPECTED = "unexpected"

SILENT_ENV, MAX_ENV = "GTF_BUILD_SILENT_SECONDS", "GTF_BUILD_MAX_MINUTES"


class AlreadyBuilding(Exception):
    """The connection has a build that is queued or running."""


@dataclass(frozen=True)
class BuildPatience:
    """How long a running build is believed. Both are guesses.

    A builder marks its record every 15 seconds; two minutes without a mark is
    eight missed in a row. Two hours is far longer than any build measured so
    far (27 seconds for 97 tables), and is there so that a build that never
    ends does not hold a builder for ever.
    """

    silent: timedelta = timedelta(seconds=120)
    longest: timedelta = timedelta(minutes=120)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> BuildPatience:
        def number(name: str) -> int | None:
            raw = env.get(name, "").strip()
            if not raw:
                return None
            if not raw.isdigit() or int(raw) < 1:
                raise ValueError(f"{name} must be a whole number, at least 1")
            return int(raw)

        silent, longest = number(SILENT_ENV), number(MAX_ENV)
        return cls(
            timedelta(seconds=silent) if silent else cls.silent,
            timedelta(minutes=longest) if longest else cls.longest,
        )


def _given_up(build: GraphBuild, now: datetime, patience: BuildPatience) -> tuple[str, str] | None:
    """The outcome and sentence for a running build that is no longer believed, or None."""
    if build.status != "running" or build.claimed_at is None:
        return None
    if now - build.claimed_at > patience.longest:
        minutes = int(patience.longest.total_seconds() // 60)
        return TOOK_TOO_LONG, f"The build ran for more than {minutes} minutes and was stopped."
    if now - (build.heard_at or build.claimed_at) > patience.silent:
        return BUILDER_STOPPED, "The builder stopped while it was building. Nothing was changed; build again."
    return None


def as_read(build: GraphBuild, now: datetime, patience: BuildPatience) -> tuple[str, str | None, str]:
    """A build's status, outcome and sentence as they should be shown now. Writes nothing."""
    given_up = _given_up(build, now, patience)
    if given_up is not None:
        return "failed", *given_up
    return build.status, build.outcome, build.detail


def unfinished(build: GraphBuild, now: datetime, patience: BuildPatience) -> bool:
    """Whether the build is still queued or at work, as far as can be told."""
    return as_read(build, now, patience)[0] in ("queued", "running")


def start(
    db: Session,
    connection_id: uuid.UUID,
    scope: list[str],
    requested_by: uuid.UUID | None,
    now: datetime,
    patience: BuildPatience,
) -> GraphBuild:
    """Add a queued build of `scope`. Raises `AlreadyBuilding` when the connection has one under way."""
    under_way = db.scalars(
        select(GraphBuild)
        .where(GraphBuild.connection_id == connection_id, GraphBuild.status.in_(("queued", "running")))
        .with_for_update()
    ).all()
    for old in under_way:
        given_up = _given_up(old, now, patience)
        if given_up is None:
            raise AlreadyBuilding
        old.status, old.finished_at = "failed", now
        old.outcome, old.detail = given_up
    db.flush()
    build = GraphBuild(
        connection_id=connection_id, requested_by=requested_by, status="queued", scope=sorted(scope), requested_at=now
    )
    try:
        with db.begin_nested():
            db.add(build)
    except IntegrityError as e:
        raise AlreadyBuilding from e
    return build


def claim(db: Session, build_id: uuid.UUID, now: datetime) -> GraphBuild | None:
    """Make a queued build this caller's, or return None when it is not there to take.

    One statement, so that of two builders given the same build one gets it.
    A build whose cancelling was asked for while it waited is not taken.
    """
    return db.scalars(
        update(GraphBuild)
        .where(GraphBuild.id == build_id, GraphBuild.status == "queued", GraphBuild.cancel_requested.is_(False))
        .values(status="running", claimed_at=now, heard_at=now)
        .returning(GraphBuild)
    ).first()


def _mine(build: GraphBuild) -> tuple[Any, ...]:
    """What makes a write the claimant's: the build is still running under the claim this caller made."""
    return (GraphBuild.id == build.id, GraphBuild.status == "running", GraphBuild.claimed_at == build.claimed_at)


def heard(db: Session, build: GraphBuild, now: datetime, **progress: Any) -> bool | None:
    """Mark a running build as still at work, with where it has got to when given (`stage`, `done`, `total`).

    Returns whether cancelling has been asked for, or None when the build is
    no longer this claimant's and should be abandoned.
    """
    return db.scalars(
        update(GraphBuild).where(*_mine(build)).values(heard_at=now, **progress).returning(GraphBuild.cancel_requested)
    ).first()


def finish(db: Session, build: GraphBuild, now: datetime, status: str, **found: Any) -> bool:
    """Write how a claimed build ended. False, and nothing written, when it is no longer this claimant's.

    With `status="succeeded"` this is also the swap: from this write on, the
    build is the connection's graph.
    """
    done = db.execute(update(GraphBuild).where(*_mine(build)).values(status=status, finished_at=now, **found))
    return done.rowcount == 1


def cancel(db: Session, build: GraphBuild, now: datetime) -> None:
    """Ask for a build to stop. One still queued is cancelled here and now; a running one stops at its next step."""
    stopped = db.execute(
        update(GraphBuild)
        .where(GraphBuild.id == build.id, GraphBuild.status == "queued")
        .values(
            status="cancelled",
            finished_at=now,
            cancel_requested=True,
            outcome=CANCELLED,
            detail="Cancelled before it started.",
        )
    )
    if stopped.rowcount == 0:
        db.execute(
            update(GraphBuild)
            .where(GraphBuild.id == build.id, GraphBuild.status == "running")
            .values(cancel_requested=True)
        )
    db.flush()
    db.refresh(build)


def fail_unstarted(db: Session, build: GraphBuild, now: datetime, outcome: str, detail: str) -> None:
    """Mark a build that was never handed to a builder as failed."""
    db.execute(
        update(GraphBuild)
        .where(GraphBuild.id == build.id, GraphBuild.status == "queued")
        .values(status="failed", finished_at=now, outcome=outcome, detail=detail)
    )


def _newest(db: Session, connection_ids: list[uuid.UUID], *only: Any) -> dict[uuid.UUID, GraphBuild]:
    if not connection_ids:
        return {}
    place = func.row_number().over(
        partition_by=GraphBuild.connection_id, order_by=(GraphBuild.requested_at.desc(), GraphBuild.id)
    )
    ranked = (
        select(GraphBuild.id, place.label("place"))
        .where(GraphBuild.connection_id.in_(connection_ids), *only)
        .subquery()
    )
    rows = db.scalars(select(GraphBuild).join(ranked, ranked.c.id == GraphBuild.id).where(ranked.c.place == 1))
    return {b.connection_id: b for b in rows}


def latest(db: Session, connection_ids: list[uuid.UUID]) -> dict[uuid.UUID, GraphBuild]:
    """Each connection's most recent build, whatever its state."""
    return _newest(db, connection_ids)


def current(db: Session, connection_ids: list[uuid.UUID]) -> dict[uuid.UUID, GraphBuild]:
    """Each connection's graph: its most recent build that succeeded. A connection with none is absent."""
    return _newest(db, connection_ids, GraphBuild.status == "succeeded")


def queued_ids(db: Session) -> list[uuid.UUID]:
    """Every build still waiting for a builder, oldest first."""
    return list(
        db.scalars(select(GraphBuild.id).where(GraphBuild.status == "queued").order_by(GraphBuild.requested_at))
    )


def request_removal(db: Session, connection_id: uuid.UUID, now: datetime) -> None:
    """Record that a connection's graph files are to be removed. Asking twice is asking once."""
    db.execute(insert(StoreRemoval).values(connection_id=connection_id, requested_at=now).on_conflict_do_nothing())


def pending_removals(db: Session) -> list[uuid.UUID]:
    return list(db.scalars(select(StoreRemoval.connection_id).order_by(StoreRemoval.requested_at)))


def removal_done(db: Session, connection_id: uuid.UUID) -> None:
    db.execute(StoreRemoval.__table__.delete().where(StoreRemoval.connection_id == connection_id))
