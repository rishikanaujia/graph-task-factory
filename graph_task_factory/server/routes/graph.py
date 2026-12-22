"""A connection's graph: reading its tables, a table, a column's values, its joins and where a value is stored;
and deciding about its joins, its columns and the descriptions of its codes, and writing notes.

Every route goes through `access.membership`, as a connection's own routes do.
Every member may read; editors and owners decide. The graph that is read is the connection's latest
build that succeeded; each answer says which. With no graph yet the answer says
so, and the page offers the build.

A table or a column is named in the query string, never in the path: the
names are a customer's and may hold any character. They are passed to the
reader, which checks them against the graph.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Query

from graph_task_factory.dal import builds, decisions, scopes
from graph_task_factory.dal.models import Connection
from graph_task_factory.dal.models import GraphBuild as GraphBuildRecord
from graph_task_factory.server import access, graph_decisions
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, ReaderDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found
from graph_task_factory.server.graph_decisions import Overlay
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import (
    ColumnDecisionRequest,
    DecisionsOut,
    DescriptionDecisionRequest,
    GraphBuild,
    GraphJoinsOut,
    GraphSearchOut,
    GraphTableOut,
    GraphTablesOut,
    GraphValuesOut,
    JoinAddRequest,
    JoinDecisionRequest,
    NoteRequest,
)
from graph_task_factory.utils.graph_view import JoinList, SearchResult, TableList, TableView, ValuePage

router = APIRouter(prefix="/api/workspaces/{workspace_id}/connections/{connection_id}/graph", tags=["graph"])

_READ = {
    401: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}
_CHANGE = _READ | {403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}
Name = Annotated[str, Query(min_length=1, max_length=512)]


@dataclass(frozen=True)
class _Graph:
    """A connection a member asked about, the build that is its graph (if any), and people's decisions about it."""

    connection: Connection
    record: GraphBuildRecord | None
    overlay: Overlay
    is_of_scope: bool = False

    @property
    def build(self) -> GraphBuild:
        """Which build the graph is. Raises "no graph" when none has been built."""
        if self.record is None:
            raise ApiError(409, "no_graph", "No graph has been built for this connection yet.")
        return GraphBuild(
            id=self.record.id,
            built_at=self.record.finished_at,
            snapshot=self.record.snapshot,
            scope_tables=len(self.record.scope),
            is_of_scope=self.is_of_scope,
            decisions_waiting=self.overlay.waiting,
        )

    @property
    def build_id(self) -> uuid.UUID | None:
        return self.record.id if self.record is not None else None

    @property
    def not_applied(self) -> list[str]:
        """Decisions the build had nothing to apply to, in the engine's words."""
        report = self.record.report if self.record is not None and self.record.report else {}
        return [str(d) for d in report.get("decisions_not_applied") or []]


def _graph(db: DbDep, user: UserDep, workspace_id: str, connection_id: str, needed: Role = Role.VIEWER) -> _Graph:
    """The connection, for a member whose role allows what is asked. "Not found" for anyone else."""
    try:
        workspace, wanted = uuid.UUID(workspace_id), uuid.UUID(connection_id)
    except ValueError:
        raise not_found() from None
    access.membership(db, user, workspace, needed)
    connection = db.get(Connection, wanted)
    if connection is None or connection.workspace_id != workspace:
        raise not_found()
    record = builds.current(db, [connection.id]).get(connection.id)
    chosen = scopes.chosen(db, [connection.id]).get(connection.id, [])
    overlay = Overlay(decisions.snapshot(db, connection.id), record.decisions if record is not None else None)
    return _Graph(connection, record, overlay, is_of_scope=record is not None and record.scope == chosen)


@router.get("/tables", response_model=GraphTablesOut, responses=_READ)
def tables(workspace_id: str, connection_id: str, db: DbDep, user: UserDep, reader: ReaderDep) -> GraphTablesOut:
    """The graph's tables and views, each with its columns, rows, values indexed and joins."""
    graph = _graph(db, user, workspace_id, connection_id)
    build = graph.build
    found = reader.ask(graph.connection.id, build.id, "tables", TableList)
    return GraphTablesOut(build=build, tables=found.tables)


@router.get("/table", response_model=GraphTableOut, responses=_READ)
def table(
    workspace_id: str, connection_id: str, name: Name, db: DbDep, user: UserDep, reader: ReaderDep
) -> GraphTableOut:
    """One table: each column as the build found it, its joins and its notes, with people's decisions laid over."""
    graph = _graph(db, user, workspace_id, connection_id)
    build = graph.build
    found = reader.ask(graph.connection.id, build.id, "table", TableView, name=name)
    return GraphTableOut(build=build, table=graph.overlay.table(found))


@router.get("/values", response_model=GraphValuesOut, responses=_READ)
def values(
    workspace_id: str,
    connection_id: str,
    table: Name,
    column: Name,
    db: DbDep,
    user: UserDep,
    reader: ReaderDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> GraphValuesOut:
    """A column's stored values with the rows that hold each, a page at a time, most frequent first."""
    graph = _graph(db, user, workspace_id, connection_id)
    build = graph.build
    if graph.overlay.off_limits_now(table, column):
        # The graph still holds them until it is built again; the decision holds from when it is made.
        raise ApiError(
            409,
            "column_off_limits",
            "This column has been excluded or marked as personal data, so its values are not shown. "
            "They leave the graph when it is built again.",
        )
    page = reader.ask(
        graph.connection.id, build.id, "values", ValuePage, table=table, column=column, offset=offset, limit=limit
    )
    return GraphValuesOut(build=build, page=page)


@router.get("/joins", response_model=GraphJoinsOut, responses=_READ)
def joins(
    workspace_id: str,
    connection_id: str,
    db: DbDep,
    user: UserDep,
    reader: ReaderDep,
    table: Annotated[str | None, Query(max_length=512)] = None,
) -> GraphJoinsOut:
    """The graph's joins, declared and found, with the evidence for each and people's decisions laid over."""
    graph = _graph(db, user, workspace_id, connection_id)
    build = graph.build
    found = reader.ask(graph.connection.id, build.id, "joins", JoinList, table=table).joins
    return GraphJoinsOut(build=build, joins=graph.overlay.joins(found, table))


@router.get("/search", response_model=GraphSearchOut, responses=_READ)
def search(
    workspace_id: str,
    connection_id: str,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    db: DbDep,
    user: UserDep,
    reader: ReaderDep,
) -> GraphSearchOut:
    """Every column that holds a value: exactly what was typed first, then values that hold a word of it."""
    graph = _graph(db, user, workspace_id, connection_id)
    build = graph.build
    found = reader.ask(graph.connection.id, build.id, "search", SearchResult, q=q)
    # A column a person has since excluded or marked is left out: the graph holds its values until it is
    # built again, and the decision holds from when it is made.
    allowed = [h for h in found.exact if not graph.overlay.off_limits_now(h.table, h.column)]
    similar = []
    for hit in found.similar:
        homes = [h for h in hit.homes if not graph.overlay.off_limits_now(h.table, h.column)]
        if homes:
            similar.append(hit.model_copy(update={"homes": homes}))
    return GraphSearchOut(build=build, result=found.model_copy(update={"exact": allowed, "similar": similar}))


@router.get("/decisions", response_model=DecisionsOut, responses=_READ)
def read_decisions(workspace_id: str, connection_id: str, db: DbDep, user: UserDep) -> DecisionsOut:
    """Everything people have decided about the graph, whether or not it is in the graph yet.

    Needs no graph and asks the reader nothing: a decision about a column
    that has since left the database is still here, to be seen and withdrawn.
    """
    graph = _graph(db, user, workspace_id, connection_id)
    return graph.overlay.everything(graph.not_applied)


def _decided(db: DbDep, graph: _Graph) -> DecisionsOut:
    """Commit a decision and answer with every decision as it now stands."""
    db.commit()
    applied = graph.record.decisions if graph.record is not None else None
    return Overlay(decisions.snapshot(db, graph.connection.id), applied).everything(graph.not_applied)


@router.put("/joins/decision", response_model=DecisionsOut, responses=_CHANGE)
def decide_join(
    workspace_id: str, connection_id: str, body: JoinDecisionRequest, db: DbDep, user: UserDep, reader: ReaderDep
) -> DecisionsOut:
    """Confirm or reject the join between two columns, or withdraw what was decided about it."""
    graph = _graph(db, user, workspace_id, connection_id, Role.EDITOR)
    if body.decision == "added":
        raise ApiError(422, "invalid_decision", "A join is added with its own request, not decided as added.")
    a, b = (body.from_table, body.from_column), (body.to_table, body.to_column)
    graph_decisions.decide_join(db, reader, graph.connection, graph.build_id, a, b, body.decision, actor=user, at=now())
    return _decided(db, graph)


@router.post("/joins", response_model=DecisionsOut, responses=_CHANGE)
def add_join(
    workspace_id: str, connection_id: str, body: JoinAddRequest, db: DbDep, user: UserDep, reader: ReaderDep
) -> DecisionsOut:
    """Say that two columns join. The next build measures it and records it as a person's."""
    graph = _graph(db, user, workspace_id, connection_id, Role.EDITOR)
    a, b = (body.from_table, body.from_column), (body.to_table, body.to_column)
    graph_decisions.decide_join(db, reader, graph.connection, graph.build_id, a, b, "added", actor=user, at=now())
    return _decided(db, graph)


@router.put("/columns/decision", response_model=DecisionsOut, responses=_CHANGE)
def decide_column(
    workspace_id: str, connection_id: str, body: ColumnDecisionRequest, db: DbDep, user: UserDep, reader: ReaderDep
) -> DecisionsOut:
    """Exclude a column, include one the rules mark, mark one they miss, or withdraw what was decided."""
    graph = _graph(db, user, workspace_id, connection_id, Role.EDITOR)
    graph_decisions.decide_column(
        db, reader, graph.connection, graph.build_id, (body.table, body.column), body.decision, actor=user, at=now()
    )
    return _decided(db, graph)


@router.put("/descriptions/decision", response_model=DecisionsOut, responses=_CHANGE)
def decide_description(
    workspace_id: str,
    connection_id: str,
    body: DescriptionDecisionRequest,
    db: DbDep,
    user: UserDep,
    reader: ReaderDep,
) -> DecisionsOut:
    """Reject the column the graph links as saying what a code column's codes mean, or withdraw that."""
    graph = _graph(db, user, workspace_id, connection_id, Role.EDITOR)
    graph_decisions.decide_description(
        db,
        reader,
        graph.connection,
        graph.build_id,
        body.table,
        body.code,
        body.description,
        body.decision,
        actor=user,
        at=now(),
    )
    return _decided(db, graph)


@router.put("/notes", response_model=DecisionsOut, responses=_CHANGE)
def write_note(
    workspace_id: str, connection_id: str, body: NoteRequest, db: DbDep, user: UserDep, reader: ReaderDep
) -> DecisionsOut:
    """Set the note on a table or on one of its columns. An empty text removes it."""
    graph = _graph(db, user, workspace_id, connection_id, Role.EDITOR)
    graph_decisions.write_note(
        db, reader, graph.connection, graph.build_id, body.table, body.column, body.text, actor=user, at=now()
    )
    return _decided(db, graph)
