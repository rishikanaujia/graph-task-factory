"""A person's decisions about a graph: recording them, and laying them over what the reader returns.

Only a build writes a graph, so a decision cannot be put into it when it is
made. It is recorded at once (`dal/decisions.py`) and applied by the next
build. Until then the graph and the decisions disagree, and a page must show
both truthfully:

- what the person decided, **now**: a join just rejected reads as rejected;
- what the graph still does, **until it is built again**: `usable` and the
  columns' values are the graph's, untouched here;
- that the two differ: `waiting`.

Whether a decision is in the graph is not judged from the graph. It is read
from the snapshot of decisions the build kept: what it was handed is what it
applied.

A decision is made about something that is in the graph: the table and the
column are checked with the reader before anything is recorded, so a typed
name cannot leave a decision about nothing. Withdrawing needs no such check; a
decision about something since dropped from the database can always be taken
back. Every decision adds its audit entry in the same transaction. Nothing
here commits.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import decisions
from graph_task_factory.dal.models import Connection, User
from graph_task_factory.server import audit
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.graphs import GraphReader
from graph_task_factory.server.routes.schemas import (
    ColumnDecisionOut,
    DecisionsOut,
    DescriptionDecisionOut,
    GraphColumnOut,
    GraphDescribesOut,
    GraphJoinOut,
    GraphNoteOut,
    GraphTableDetail,
    JoinDecisionOut,
)
from graph_task_factory.utils.graph_view import JoinView, TableView

Ref = tuple[str, str]

# What a decision about a join makes its status.
_STATUS = {"confirmed": "confirmed", "added": "confirmed", "rejected": "rejected"}


def _refused(message: str) -> ApiError:
    return ApiError(422, "invalid_decision", message)


def check_column(reader: GraphReader, connection_id: uuid.UUID, build_id: uuid.UUID, column: Ref) -> None:
    """Raise "not in this graph" unless the table has that column. The reader refuses a table that is not there."""
    table = reader.ask(connection_id, build_id, "table", TableView, name=column[0])
    if all(c.name != column[1] for c in table.columns):
        raise ApiError(404, "not_in_graph", "That column is not in this graph.")


def decide_join(
    db: Db,
    reader: GraphReader,
    connection: Connection,
    build_id: uuid.UUID | None,
    a: Ref,
    b: Ref,
    decision: str | None,
    *,
    actor: User,
    at: datetime,
) -> None:
    """Confirm, reject or add the join between two columns, or withdraw with `decision=None`."""
    if decision is not None:
        if decision not in decisions.JOIN_DECISIONS:
            raise _refused("A join can be confirmed, rejected or added.")
        if a == b:
            raise _refused("A join is between two different columns.")
        if build_id is None:
            raise ApiError(409, "no_graph", "No graph has been built for this connection yet.")
        for column in (a, b):
            check_column(reader, connection.id, build_id, column)
    decisions.decide_join(db, connection.id, a, b, decision, actor.id, at)
    first, second = decisions.ordered(a, b)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="graph.join_decided",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={
            "id": str(connection.id),
            "between": [".".join(first), ".".join(second)],
            "decision": decision or "withdrawn",
        },
    )


def decide_column(
    db: Db,
    reader: GraphReader,
    connection: Connection,
    build_id: uuid.UUID | None,
    column: Ref,
    decision: str | None,
    *,
    actor: User,
    at: datetime,
) -> None:
    """Exclude, include or mark a column, or withdraw with `decision=None`."""
    if decision is not None:
        if decision not in decisions.COLUMN_DECISIONS:
            raise _refused("A column can be excluded, included or marked as personal data.")
        if build_id is None:
            raise ApiError(409, "no_graph", "No graph has been built for this connection yet.")
        check_column(reader, connection.id, build_id, column)
    decisions.decide_column(db, connection.id, column, decision, actor.id, at)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="graph.column_decided",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"id": str(connection.id), "column": ".".join(column), "decision": decision or "withdrawn"},
    )


def decide_description(
    db: Db,
    reader: GraphReader,
    connection: Connection,
    build_id: uuid.UUID | None,
    table: str,
    code: str,
    description: str,
    decision: str | None,
    *,
    actor: User,
    at: datetime,
) -> None:
    """Reject the description the graph links to a code column, or withdraw with `decision=None`. Only a pair the
    graph links can be rejected; withdrawing needs no graph."""
    if decision is not None:
        if decision not in decisions.DESCRIPTION_DECISIONS:
            raise _refused("A code column's description can be rejected.")
        if build_id is None:
            raise ApiError(409, "no_graph", "No graph has been built for this connection yet.")
        found = reader.ask(connection.id, build_id, "table", TableView, name=table)
        if all((d.code, d.description) != (code, description) for d in found.describes):
            raise ApiError(404, "not_in_graph", "The graph does not link those two columns.")
    decisions.decide_description(db, connection.id, table, code, description, decision, actor.id, at)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="graph.description_decided",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={
            "id": str(connection.id),
            "code": f"{table}.{code}",
            "description": f"{table}.{description}",
            "decision": decision or "withdrawn",
        },
    )


def write_note(
    db: Db,
    reader: GraphReader,
    connection: Connection,
    build_id: uuid.UUID | None,
    table: str,
    column: str,
    text: str,
    *,
    actor: User,
    at: datetime,
) -> None:
    """Set or clear the note on a table, or on one of its columns."""
    if text.strip():
        if build_id is None:
            raise ApiError(409, "no_graph", "No graph has been built for this connection yet.")
        if column:
            check_column(reader, connection.id, build_id, (table, column))
        else:
            reader.ask(connection.id, build_id, "table", TableView, name=table)
    decisions.write_note(db, connection.id, table, column, text, actor.id, actor.email, at)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="graph.note_set",
        workspace_id=connection.workspace_id,
        target=connection.name,
        # Where the note is and how long, not what it says: a note may quote the database.
        details={
            "id": str(connection.id),
            "on": f"{table}.{column}" if column else table,
            "characters": len(text.strip()),
        },
    )


class Overlay:
    """The decisions as they are now, and as the graph was built with, laid over what the reader returns."""

    def __init__(self, now: dict[str, Any], applied: dict[str, Any] | None) -> None:
        self._now_raw = now
        self._now, self._then = decisions.as_map(now), decisions.as_map(applied)

    @property
    def waiting(self) -> int:
        return sum(1 for thing in self._now.keys() | self._then.keys() if self._now.get(thing) != self._then.get(thing))

    def off_limits_now(self, table: str, column: str) -> bool:
        """Whether a person has decided that this column's values are not to be read: excluded, or marked
        as personal data. As decided now, whether or not the graph has been built with it."""
        return self._now.get(("column", table, column)) in ("excluded", "marked")

    def _differs(self, thing: tuple) -> bool:
        return self._now.get(thing) != self._then.get(thing)

    def joins(self, found: list[JoinView], table: str | None = None) -> list[GraphJoinOut]:
        """The graph's joins with each decision laid over, then joins a person vouched for that it does not have yet."""
        out, seen = [], set()
        for join in found:
            first, second = decisions.ordered((join.from_table, join.from_column), (join.to_table, join.to_column))
            thing = ("join", *first, *second)
            seen.add(thing)
            decided = self._now.get(thing)
            status = join.status
            if decided is not None:
                status = _STATUS[decided]
            elif thing in self._then:
                # Withdrawn since the build: the graph still carries the decision; the page shows it gone.
                status = None if join.origin == "declared" else "proposed"
            out.append(
                GraphJoinOut(
                    **join.model_dump(exclude={"status"}), status=status, decision=decided, waiting=self._differs(thing)
                )
            )
        for thing, decided in sorted(self._now.items()):
            if thing[0] != "join" or thing in seen or decided == "rejected":
                continue
            _, a_table, a_column, b_table, b_column = thing
            if table is not None and table not in (a_table, b_table):
                continue
            # Not in the graph until the next build measures it: shown with no figures, and not usable yet.
            out.append(
                GraphJoinOut(
                    from_table=a_table,
                    from_column=a_column,
                    to_table=b_table,
                    to_column=b_column,
                    origin="recorded",
                    status="confirmed",
                    evidence="person",
                    measured=None,
                    shared=None,
                    overlap_from=None,
                    overlap_to=None,
                    unique_from=None,
                    unique_to=None,
                    cardinality=None,
                    confidence=None,
                    partial=None,
                    blocked=None,
                    usable=False,
                    decision=decided,
                    waiting=True,
                )
            )
        return out

    def notes(self, table: str) -> list[GraphNoteOut]:
        """The notes on a table and its columns as they are now, the table's own first."""
        return [
            GraphNoteOut(table=t, column=c, text=text, author=author, waiting=self._differs(("note", t, c)))
            for t, c, text, author in self._now_raw.get("notes", [])
            if t == table
        ]

    def describes(self, found: TableView) -> list[GraphDescribesOut]:
        """The table's linked codes with each decision laid over. Meanings of a column a person has made off limits
        since are not shown, as its values are not."""
        out = []
        for d in found.describes:
            thing = ("description", found.name, d.code, d.description)
            hidden = self.off_limits_now(found.name, d.code) or self.off_limits_now(found.name, d.description)
            out.append(
                GraphDescribesOut(
                    **d.model_dump(exclude={"meanings"}),
                    meanings=[] if hidden else d.meanings,
                    decision=self._now.get(thing),
                    waiting=self._differs(thing),
                    meanings_hidden=hidden,
                )
            )
        return out

    def table(self, found: TableView) -> GraphTableDetail:
        columns = [
            GraphColumnOut(
                **c.model_dump(),
                decision=self._now.get(("column", found.name, c.name)),
                waiting=self._differs(("column", found.name, c.name)),
            )
            for c in found.columns
        ]
        return GraphTableDetail(
            name=found.name,
            is_view=found.is_view,
            rows=found.rows,
            columns=columns,
            joins=self.joins(found.joins, found.name),
            notes=self.notes(found.name),
            describes=self.describes(found),
        )

    def everything(self, not_applied: list[str]) -> DecisionsOut:
        raw = self._now_raw
        return DecisionsOut(
            joins=[
                JoinDecisionOut(
                    a_table=a_t,
                    a_column=a_c,
                    b_table=b_t,
                    b_column=b_c,
                    decision=d,
                    waiting=self._differs(("join", a_t, a_c, b_t, b_c)),
                )
                for a_t, a_c, b_t, b_c, d in raw.get("joins", [])
            ],
            columns=[
                ColumnDecisionOut(table=t, column=c, decision=d, waiting=self._differs(("column", t, c)))
                for t, c, d in raw.get("columns", [])
            ],
            descriptions=[
                DescriptionDecisionOut(
                    table=t, code=c, description=s, decision=d, waiting=self._differs(("description", t, c, s))
                )
                for t, c, s, d in raw.get("descriptions", [])
            ],
            notes=[
                GraphNoteOut(table=t, column=c, text=text, author=author, waiting=self._differs(("note", t, c)))
                for t, c, text, author in raw.get("notes", [])
            ],
            waiting=self.waiting,
            not_applied=not_applied,
        )
