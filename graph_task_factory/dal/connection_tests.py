"""The life of a connection test: asked for, claimed by one worker, finished once.

The record is the truth; whatever carries the request to a worker only says
"look at this one". So every step here is a conditional write, and none
depends on an earlier step having cleaned up after itself:

- `start` adds a queued test, and the database refuses a second unfinished one
  for the same connection;
- `claim` moves it to running, and only one caller can;
- `finish` writes the result, and only while the test is still the claimant's.

A test that has waited too long is not swept by anything. It is read as failed
by `as_read`, and written as failed by the next `start`, which is the moment
its place is needed.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import ConnectionTest

# How a test can end that the engine does not know about, because it never got
# as far as the engine or never came back from it.
ADDRESS_NOT_ALLOWED = "address_not_allowed"
BAD_ADDRESS = "bad_address"
SECRET_UNREADABLE = "secret_unreadable"  # noqa: S105  (an outcome's name, not a secret)
NOT_PICKED_UP = "not_picked_up"
DID_NOT_FINISH = "did_not_finish"
COULD_NOT_BE_QUEUED = "could_not_be_queued"
UNEXPECTED = "unexpected"

QUEUED_ENV, RUNNING_ENV = "GTF_TEST_QUEUED_SECONDS", "GTF_TEST_RUNNING_SECONDS"


class AlreadyTesting(Exception):
    """The connection has a test that is queued or running."""


@dataclass(frozen=True)
class Patience:
    """How long an unfinished test is believed. Both are guesses.

    A test connects within 10 seconds and each of its few queries has 30, so
    one that has run for two minutes is not coming back. A minute in the queue
    means no worker is taking work.
    """

    queued: timedelta = timedelta(seconds=60)
    running: timedelta = timedelta(seconds=120)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Patience:
        def seconds(name: str, default: timedelta) -> timedelta:
            raw = env.get(name, "").strip()
            if not raw:
                return default
            if not raw.isdigit() or int(raw) < 1:
                raise ValueError(f"{name} must be a whole number of seconds, at least 1")
            return timedelta(seconds=int(raw))

        return cls(seconds(QUEUED_ENV, cls.queued), seconds(RUNNING_ENV, cls.running))


def _given_up(test: ConnectionTest, now: datetime, patience: Patience) -> tuple[str, str] | None:
    """The outcome and sentence for an unfinished test that has waited too long, or None."""
    if test.status == "queued" and now - test.requested_at > patience.queued:
        return NOT_PICKED_UP, f"No worker picked the test up within {patience.queued.seconds} seconds."
    if test.status == "running" and test.claimed_at is not None and now - test.claimed_at > patience.running:
        return DID_NOT_FINISH, f"The test did not finish within {patience.running.seconds} seconds."
    return None


def as_read(test: ConnectionTest, now: datetime, patience: Patience) -> tuple[str, str | None, str]:
    """A test's status, outcome and sentence as they should be shown now. Writes nothing."""
    given_up = _given_up(test, now, patience)
    if given_up is not None:
        return "failed", *given_up
    return test.status, test.outcome, test.detail


def start(
    db: Session, connection_id: uuid.UUID, requested_by: uuid.UUID | None, now: datetime, patience: Patience
) -> ConnectionTest:
    """Add a queued test. Raises `AlreadyTesting` when the connection has one under way. Does not commit."""
    unfinished = db.scalars(
        select(ConnectionTest)
        .where(ConnectionTest.connection_id == connection_id, ConnectionTest.status.in_(("queued", "running")))
        .with_for_update()
    ).all()
    for old in unfinished:
        given_up = _given_up(old, now, patience)
        if given_up is None:
            raise AlreadyTesting
        old.status, old.finished_at = "failed", now
        old.outcome, old.detail = given_up
    db.flush()
    test = ConnectionTest(connection_id=connection_id, requested_by=requested_by, status="queued", requested_at=now)
    try:
        # A savepoint, so that being refused does not undo what the caller did before.
        with db.begin_nested():
            db.add(test)
    except IntegrityError as e:
        # Another request started one between the look above and this insert.
        raise AlreadyTesting from e
    return test


def claim(db: Session, test_id: uuid.UUID, now: datetime, patience: Patience) -> ConnectionTest | None:
    """Make a queued test this caller's, or return None when it is not there to take. Does not commit.

    One statement: of two workers given the same test, the database lets one
    through. A test that waited too long is left alone; it has already been
    shown as failed.
    """
    return db.scalars(
        update(ConnectionTest)
        .where(
            ConnectionTest.id == test_id,
            ConnectionTest.status == "queued",
            ConnectionTest.requested_at > now - patience.queued,
        )
        .values(status="running", claimed_at=now)
        .returning(ConnectionTest)
    ).first()


def finish(db: Session, test: ConnectionTest, now: datetime, *, succeeded: bool, **found: Any) -> bool:
    """Write a claimed test's result. False, and nothing written, when it is no longer this claimant's. Does not commit.

    `found` are the columns learned: outcome, detail, tables, views, can_write,
    write_reason, was_encrypted, server_version, seconds.
    """
    done = db.execute(
        update(ConnectionTest)
        .where(
            ConnectionTest.id == test.id,
            ConnectionTest.status == "running",
            ConnectionTest.claimed_at == test.claimed_at,
        )
        .values(status="succeeded" if succeeded else "failed", finished_at=now, **found)
    )
    return done.rowcount == 1


def fail_unstarted(db: Session, test: ConnectionTest, now: datetime, outcome: str, detail: str) -> None:
    """Mark a test that was never handed to a worker as failed. Does not commit."""
    db.execute(
        update(ConnectionTest)
        .where(ConnectionTest.id == test.id, ConnectionTest.status == "queued")
        .values(status="failed", finished_at=now, outcome=outcome, detail=detail)
    )
