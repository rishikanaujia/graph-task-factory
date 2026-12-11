"""What a job's model work used, written as it goes, and whether the workspace's limit stops it
(docs/product/R6.md).

A job makes one `Spending` over the clients it will ask. After each stretch of
work (a run's proposing, each task of a run or an evaluation, an edit) it
calls `count`, which writes a usage line for each model asked since the last
call, costed at the price in force. So work that is interrupted has been
counted up to the last stretch it finished; what a runner was doing when it
died is not counted.

Before each task, a run and an evaluation ask `stops`. It is the platform's
one rule (`dal.cost.refusal`) and fails closed: when what the month has cost
cannot be read, the work stops.

Usage is written whether or not the job still owns its record: what was asked
of a model was asked.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import cost
from graph_task_factory.engine.llm.usage import Meter

log = logging.getLogger(__name__)

COULD_NOT_BE_READ = "What this workspace has spent this month could not be read, so its limit could not be checked."


class Spending:
    """One job's model work: counted as it goes, and held to the workspace's limit."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        clients: Iterable[object | None],
        *,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        kind: str,
        record_id: uuid.UUID,
        currency: str,
        now: Callable[[], datetime],
    ) -> None:
        held = [c for c in clients if c is not None]
        self._sessions, self._meter, self._now, self._currency = session_factory, Meter(held), now, currency
        self._of = {"workspace_id": workspace_id, "connection_id": connection_id, "kind": kind, "record_id": record_id}
        self._workspace = workspace_id
        named = {(str(getattr(c, "provider", "")), str(getattr(c, "model", ""))) for c in held}
        self._models = [{"provider": provider, "model": model} for provider, model in sorted(named)]

    def count(self) -> None:
        """Write what was used since the last call. Nothing when no model was asked."""
        used = self._meter.take()
        if not used:
            return
        with self._sessions() as db:
            cost.record(db, **self._of, used=used, at=self._now())
            db.commit()

    def count_quietly(self) -> None:
        """As `count`, for a place where failing must not undo what the job has already written."""
        try:
            self.count()
        except SQLAlchemyError as e:
            # The driver's text can repeat the database's address, which holds its password.
            log.error(
                "%s %s: its usage could not be written (%s)", self._of["kind"], self._of["record_id"], type(e).__name__
            )

    def stops(self) -> str | None:
        """Why the workspace's limit stops this work now, or None when it does not."""
        try:
            with self._sessions() as db:
                refused = cost.refusal(db, self._workspace, self._now(), self._models, self._currency)
        except SQLAlchemyError as e:
            log.error(
                "%s %s: the month's cost could not be read (%s)",
                self._of["kind"],
                self._of["record_id"],
                type(e).__name__,
            )
            return COULD_NOT_BE_READ
        return refused.reason if refused is not None else None
