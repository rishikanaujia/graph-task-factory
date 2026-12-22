"""What people decided about a connection's graph: joins, columns, codes' descriptions and notes (docs/platform/P4.md,
docs/product/R17.md).

A decision is written here the moment it is made, and applied to the graph by
the next build. This module keeps the decisions, and answers the one question
that links the two: which decisions are not yet in the graph.

That is answered from a **snapshot**: every decision of a connection as plain
data. A build takes one when it is taken up, applies it, and keeps it. The
decisions as they are now, compared with the snapshot of the build that is the
graph, give exactly what has changed since, withdrawals included.

A join's two columns are kept in sorted order, so that a pair has one decision
whichever way round the join is written. Nothing here commits.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import ColumnDecision, DescriptionDecision, GraphNote, JoinDecision

JOIN_DECISIONS = ("confirmed", "rejected", "added")
COLUMN_DECISIONS = ("excluded", "included", "marked")
# A pair the graph links is already used: there is nothing to confirm.
DESCRIPTION_DECISIONS = ("rejected",)

Ref = tuple[str, str]


def ordered(a: Ref, b: Ref) -> tuple[Ref, Ref]:
    """A join's two columns in the order they are stored in."""
    return (a, b) if a <= b else (b, a)


def decide_join(
    db: Session, connection_id: uuid.UUID, a: Ref, b: Ref, decision: str | None, by: uuid.UUID | None, at: datetime
) -> None:
    """Record a decision about the join between two columns, or withdraw it with `decision=None`."""
    (a_table, a_column), (b_table, b_column) = ordered(a, b)
    key = {
        "connection_id": connection_id,
        "a_table": a_table,
        "a_column": a_column,
        "b_table": b_table,
        "b_column": b_column,
    }
    if decision is None:
        db.execute(delete(JoinDecision).filter_by(**key))
        return
    if decision not in JOIN_DECISIONS:
        raise ValueError(f"Not a decision about a join: {decision}")
    values = {"decision": decision, "decided_by": by, "decided_at": at}
    db.execute(
        insert(JoinDecision).values(**key, **values).on_conflict_do_update(index_elements=list(key), set_=values)
    )


def decide_column(
    db: Session, connection_id: uuid.UUID, column: Ref, decision: str | None, by: uuid.UUID | None, at: datetime
) -> None:
    """Record a decision about a column, or withdraw it with `decision=None`."""
    key = {"connection_id": connection_id, "table_name": column[0], "column_name": column[1]}
    if decision is None:
        db.execute(delete(ColumnDecision).filter_by(**key))
        return
    if decision not in COLUMN_DECISIONS:
        raise ValueError(f"Not a decision about a column: {decision}")
    values = {"decision": decision, "decided_by": by, "decided_at": at}
    db.execute(
        insert(ColumnDecision).values(**key, **values).on_conflict_do_update(index_elements=list(key), set_=values)
    )


def decide_description(
    db: Session,
    connection_id: uuid.UUID,
    table: str,
    code: str,
    description: str,
    decision: str | None,
    by: uuid.UUID | None,
    at: datetime,
) -> None:
    """Record a decision about a code column's description, or withdraw it with `decision=None`."""
    key = {"connection_id": connection_id, "table_name": table, "code_column": code, "description_column": description}
    if decision is None:
        db.execute(delete(DescriptionDecision).filter_by(**key))
        return
    if decision not in DESCRIPTION_DECISIONS:
        raise ValueError(f"Not a decision about a description: {decision}")
    values = {"decision": decision, "decided_by": by, "decided_at": at}
    db.execute(
        insert(DescriptionDecision).values(**key, **values).on_conflict_do_update(index_elements=list(key), set_=values)
    )


def write_note(
    db: Session,
    connection_id: uuid.UUID,
    table: str,
    column: str,
    text: str,
    author_id: uuid.UUID | None,
    author: str,
    at: datetime,
) -> None:
    """Set the note on a table (`column=""`) or on a column. An empty text removes the note."""
    key = {"connection_id": connection_id, "table_name": table, "column_name": column}
    if not text.strip():
        db.execute(delete(GraphNote).filter_by(**key))
        return
    values = {"text": text.strip(), "author_id": author_id, "author": author, "changed_at": at}
    db.execute(insert(GraphNote).values(**key, **values).on_conflict_do_update(index_elements=list(key), set_=values))


def snapshots(db: Session, connection_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """Every decision of each connection, as plain data. Four queries however many connections.

        {"joins":        [[a_table, a_column, b_table, b_column, decision], ...],
         "columns":      [[table, column, decision], ...],
         "descriptions": [[table, code_column, description_column, decision], ...],
         "notes":        [[table, column, text, author], ...]}

    Each list is sorted, so that the same decisions give the same snapshot. A
    snapshot kept before there were decisions about descriptions has none.
    """
    ids = list(connection_ids)
    found: dict[uuid.UUID, dict[str, Any]] = {
        i: {"joins": [], "columns": [], "descriptions": [], "notes": []} for i in ids
    }
    if not ids:
        return found
    for j in db.scalars(select(JoinDecision).where(JoinDecision.connection_id.in_(ids))):
        found[j.connection_id]["joins"].append([j.a_table, j.a_column, j.b_table, j.b_column, j.decision])
    for c in db.scalars(select(ColumnDecision).where(ColumnDecision.connection_id.in_(ids))):
        found[c.connection_id]["columns"].append([c.table_name, c.column_name, c.decision])
    for d in db.scalars(select(DescriptionDecision).where(DescriptionDecision.connection_id.in_(ids))):
        found[d.connection_id]["descriptions"].append([d.table_name, d.code_column, d.description_column, d.decision])
    for n in db.scalars(select(GraphNote).where(GraphNote.connection_id.in_(ids))):
        found[n.connection_id]["notes"].append([n.table_name, n.column_name, n.text, n.author])
    for snapshot in found.values():
        for rows in snapshot.values():
            rows.sort()
    return found


def snapshot(db: Session, connection_id: uuid.UUID) -> dict[str, Any]:
    return snapshots(db, [connection_id])[connection_id]


def as_map(taken: dict[str, Any] | None) -> dict[tuple, Any]:
    """A snapshot as what each thing was decided to be, keyed by the thing."""
    taken = taken or {}
    decided: dict[tuple, Any] = {}
    for *pair, decision in taken.get("joins", []):
        decided[("join", *pair)] = decision
    for table, column, decision in taken.get("columns", []):
        decided[("column", table, column)] = decision
    for table, code, description, decision in taken.get("descriptions", []):
        decided[("description", table, code, description)] = decision
    for table, column, text, _author in taken.get("notes", []):
        decided[("note", table, column)] = text
    return decided


def waiting(now: dict[str, Any], applied: dict[str, Any] | None) -> int:
    """How many joins, columns, descriptions and notes are decided differently now than in `applied`.

    `applied` is the snapshot kept by the build that is the graph, or None when
    there is no graph or it was built before decisions were kept. A decision
    made, changed or withdrawn since each counts once.
    """
    current, built = as_map(now), as_map(applied)
    return sum(1 for thing in current.keys() | built.keys() if current.get(thing) != built.get(thing))
