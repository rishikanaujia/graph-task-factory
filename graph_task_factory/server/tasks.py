"""Tasks, as the API reads them: a task's package, and how the part of the graph it uses stands now
(docs/platform/P6.md).

The API opens no package and no graph. It finds the task in its own database,
asks the reader for the package by three ids, and asks the reader how the
task's tables and joins stand in the connection's graph as it is now.

**Whether the data has changed is said as far as the graph knows.** A package
records each table it reads as it was when the task was validated; a graph
records the same at each build. Comparing the two needs no connection to the
customer's database, and is only as fresh as the graph's last build, which the
answer names.

**A task is never withheld because something about it cannot be read.** A
package that is missing or damaged, a graph that is gone: the task's record is
still returned, with what could not be read and why.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, decisions
from graph_task_factory.dal import tasks as records
from graph_task_factory.dal.models import Connection, TaskReview, TaskRevision, User
from graph_task_factory.dal.tasks import Listed
from graph_task_factory.server import audit
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.graph_decisions import Overlay
from graph_task_factory.server.graphs import GraphReader, PackageUnreadable
from graph_task_factory.server.routes.schemas import TaskGraphOut, TaskJoinOut, TaskTableOut
from graph_task_factory.utils.package_view import (
    MAX_ARCHIVE,
    ArchiveItem,
    GraphStateView,
    PackageView,
    TableStateView,
)

__all__ = ["MAX_ARCHIVE", "RESULT_ROWS", "archive", "graph", "package", "review", "table_state"]

# Rows of a task's expected result returned with the task. A guess: enough to judge a task by,
# and no page is asked to draw thousands. The whole result is in the download.
RESULT_ROWS = 200

_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# A package's place as a revision records it: three ids under packages/, and nothing else.
_PLACE = re.compile(rf"packages/({_ID})/({_ID})/({_ID})")


@dataclass(frozen=True)
class Read:
    """What could be read of something, or why it could not."""

    value: object | None
    problem: str = ""


def package(reader: GraphReader, revision: TaskRevision) -> Read:
    """The revision's package from the reader, or why it cannot be read. Raises only when the reader cannot be asked."""
    ids = place(revision)
    if ids is None:
        # Never sent to the reader: only three ids name a package.
        return Read(None, "This task's package is not where a package can be.")
    connection_id, run_id, task_id = ids
    try:
        return Read(reader.package(connection_id, run_id, task_id, RESULT_ROWS))
    except PackageUnreadable as e:
        return Read(None, str(e))


def table_state(then: TableStateView, now: TableStateView | None) -> TaskTableOut:
    """Whether a table is now as a package recorded it, by the strongest evidence both sides have."""
    name = then.name
    if now is None:
        return TaskTableOut(name=name, state="not_in_graph", detail="It is not in the graph now.")
    if then.signature and now.signature and then.signature != now.signature:
        return TaskTableOut(name=name, state="changed", detail="Its columns have changed.")
    if then.checksum is not None and now.checksum is not None:
        if then.checksum == now.checksum:
            return TaskTableOut(name=name, state="unchanged", detail="Its checksum is the same.")
        return TaskTableOut(name=name, state="changed", detail="Its data has changed.")
    if then.rows is not None and now.rows is not None:
        if then.rows != now.rows:
            detail = f"It had {then.rows:,} rows and has {now.rows:,}."
            return TaskTableOut(name=name, state="changed", detail=detail)
        return TaskTableOut(
            name=name,
            state="unchanged",
            detail="It has the same number of rows. No checksum was taken, so a change that kept the count "
            "would not show.",
        )
    return TaskTableOut(name=name, state="not_known", detail="Its state was not recorded, so it cannot be compared.")


def _joins(found: PackageView, state: GraphStateView, overlay: Overlay) -> list[TaskJoinOut]:
    """Each join of the task's outline, as the graph and people's decisions have it now."""

    def ends_of(join: object) -> tuple:
        return decisions.ordered((join.from_table, join.from_column), (join.to_table, join.to_column))  # type: ignore[attr-defined]

    in_graph = {ends_of(join) for join in state.joins}
    # With people's decisions laid over: one made since the build shows here before it is in the graph.
    now = {ends_of(join): join for join in overlay.joins(state.joins)}
    out = []
    for join in found.outline.joins if found.outline else []:
        ends = ends_of(join)
        current = now.get(ends)
        out.append(
            TaskJoinOut(
                from_table=join.from_table,
                from_column=join.from_column,
                to_table=join.to_table,
                to_column=join.to_column,
                in_graph=ends in in_graph,
                usable=current.usable if current is not None and ends in in_graph else None,
                decision=current.decision if current is not None else None,
                waiting=current.waiting if current is not None else False,
            )
        )
    return out


def graph(db: Db, reader: GraphReader, connection: Connection, found: PackageView) -> Read:
    """How the task's tables and joins stand in the connection's graph now, or why that cannot be said."""
    record = builds.current(db, [connection.id]).get(connection.id)
    if record is None:
        return Read(None, "This connection has no graph now, so the task's tables cannot be compared.")
    names = sorted({t.name for t in found.tables} | set(found.outline.tables if found.outline else []))
    if not names:
        return Read(TaskGraphOut(built_at=record.finished_at, snapshot=record.snapshot, tables=[], joins=[]))
    try:
        state = reader.ask(connection.id, record.id, "state", GraphStateView, table=names)
    except ApiError as e:
        return Read(None, e.message)
    now = {t.name: t for t in state.tables}
    overlay = Overlay(decisions.snapshot(db, connection.id), record.decisions)
    return Read(
        TaskGraphOut(
            built_at=record.finished_at,
            snapshot=record.snapshot,
            tables=[table_state(then, now.get(then.name)) for then in found.tables],
            joins=_joins(found, state, overlay),
        )
    )


def place(revision: TaskRevision) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID] | None:
    """The three ids of a revision's package, or None when its record is not three ids under packages/."""
    found = _PLACE.fullmatch(revision.package)
    return tuple(uuid.UUID(part) for part in found.groups()) if found is not None else None  # type: ignore[return-value]


def review(
    db: Db, connection: Connection, entry: Listed, asked: dict[str, Any], *, actor: User, at: datetime
) -> TaskReview:
    """Record a person's review of the named revision, with its audit entry. Does not commit.

    `asked` has `revision`, `decision`, `reason` and `note`. Refused, with the
    reason, when the review cannot be recorded.
    """
    try:
        made = records.review(
            db, entry.task, asked["revision"], asked["decision"], asked["reason"], asked["note"], actor.id, at
        )
    except records.InvalidReview as e:
        raise ApiError(422, "invalid_review", str(e)) from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="task.reviewed",
        workspace_id=connection.workspace_id,
        target=connection.name,
        # That a note was written and how long, not what it says: a note may quote the database.
        details={
            "task": str(entry.task.id),
            "revision": entry.revision.number,
            "decision": made.decision,
            "reason": made.reason,
            "note_characters": len(made.note),
        },
    )
    return made


def archive(
    db: Db,
    reader: GraphReader,
    connection: Connection,
    entries: list[Listed],
    *,
    one: bool,
    actor: User,
    at: datetime,
) -> bytes:
    """The packages of the given tasks as one archive, with the audit entry of the download. Does not commit.

    An archive holds reference SQL and result rows from the customer's
    database, so every download is recorded: who, which connection, how many
    tasks, and for one task which.
    """
    items = []
    for entry in entries:
        ids = place(entry.revision)
        if ids is None:
            if one:
                raise ApiError(409, "package_unreadable", "This task's package is not where a package can be.")
            continue
        items.append(ArchiveItem(connection_id=ids[0], run_id=ids[1], task_id=ids[2], id=entry.task.id))
    if not items:
        raise ApiError(409, "nothing_to_download", "There is no task to download.")
    try:
        held = reader.archive(items, strict=one)
    except PackageUnreadable as e:
        raise ApiError(409, "package_unreadable", str(e)) from e
    details: dict[str, Any] = {"id": str(connection.id), "tasks": len(items), "bytes": len(held)}
    if one:
        details["task"] = str(entries[0].task.id)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="tasks.downloaded",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details=details,
    )
    return held
