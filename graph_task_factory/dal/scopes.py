"""What a connection offers and what was chosen from it: the catalogue and the scope.

The catalogue is written by the worker when a connection test succeeds, and
replaced whole each time. The scope is a list of names from it. Nothing here
commits.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import Catalogue, Scope

# The most tables and views kept for one connection. A guess: a scope is chosen
# by a person from a list, and a list longer than this is not one a person
# reads. The catalogue says when the database had more.
MAX_LISTED = 5_000


class UnknownTables(Exception):
    """Names asked for a scope that the connection does not offer."""

    def __init__(self, names: list[str]) -> None:
        super().__init__(", ".join(names))
        self.names = names


class NothingOnOffer(Exception):
    """The connection has no catalogue yet: no test of it has succeeded."""


def keep_catalogue(db: Session, connection_id: uuid.UUID, read_at: datetime, listed: Iterable[dict[str, Any]]) -> None:
    """Replace a connection's catalogue with what a test just read."""
    tables = sorted(listed, key=lambda t: t["name"])
    values = {"read_at": read_at, "tables": tables[:MAX_LISTED], "truncated": len(tables) > MAX_LISTED}
    db.execute(
        insert(Catalogue)
        .values(connection_id=connection_id, **values)
        .on_conflict_do_update(index_elements=[Catalogue.connection_id], set_=values)
    )


def forget_catalogue(db: Session, connection_id: uuid.UUID) -> None:
    """Drop a catalogue that no longer describes where the connection goes. The next successful test makes another."""
    db.execute(delete(Catalogue).where(Catalogue.connection_id == connection_id))


def missing_from(catalogue: Catalogue | None, names: Iterable[str]) -> list[str]:
    """The names that the catalogue does not hold, sorted. All of them when there is no catalogue."""
    offered = {t["name"] for t in catalogue.tables} if catalogue is not None else set()
    return sorted(set(names) - offered)


def set_scope(
    db: Session, connection_id: uuid.UUID, names: Iterable[str], changed_by: uuid.UUID | None, at: datetime
) -> Scope:
    """Make `names` the connection's scope. Each must be in its catalogue.

    Raises `NothingOnOffer` when there is no catalogue to choose from, and
    `UnknownTables` naming what is not in it.
    """
    catalogue = db.get(Catalogue, connection_id)
    if catalogue is None:
        raise NothingOnOffer
    wanted = sorted(set(names))
    unknown = missing_from(catalogue, wanted)
    if unknown:
        raise UnknownTables(unknown)
    scope = db.get(Scope, connection_id)
    if scope is None:
        scope = Scope(connection_id=connection_id, tables=wanted, changed_by=changed_by, changed_at=at)
        db.add(scope)
    else:
        scope.tables, scope.changed_by, scope.changed_at = wanted, changed_by, at
    db.flush()
    return scope


def chosen(db: Session, connection_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    """The names each connection's scope holds, sorted. A connection with no scope is absent."""
    if not connection_ids:
        return {}
    rows = db.scalars(select(Scope).where(Scope.connection_id.in_(connection_ids)))
    return {s.connection_id: list(s.tables) for s in rows}
