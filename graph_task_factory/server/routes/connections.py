"""A workspace's connections: list, add, read, change, delete, test.

Every route goes through `access.membership`: a person who is not in the
workspace is told "not found", as is anyone asking for a connection that is in
another workspace. Viewers read; editors and owners change.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response
from sqlalchemy import select

from graph_task_factory.dal import builds, decisions, scopes
from graph_task_factory.dal.models import Catalogue, Connection, ConnectionTest, GraphBuild, Scope
from graph_task_factory.server import access, connections
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, JobsDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import (
    BuildList,
    BuildOut,
    CatalogueOut,
    ConnectionChangeRequest,
    ConnectionCreateRequest,
    ConnectionList,
    ConnectionOut,
    ConnectionTestList,
    ConnectionTestOut,
    ListedTable,
    ScopeOut,
    ScopeRequest,
)

router = APIRouter(prefix="/api/workspaces/{workspace_id}/connections", tags=["connections"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
_CHANGE = _READ | {
    403: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}
# The most tests, and the most builds, of one connection returned at once: enough history for a screen.
_TESTS_SHOWN = 20
_BUILDS_SHOWN = 20


def _id(text: str) -> uuid.UUID:
    try:
        return uuid.UUID(text)
    except ValueError:
        # An id that is not an id names nothing.
        raise not_found() from None


def _found(db: DbDep, user: UserDep, workspace_id: str, connection_id: str, needed: Role) -> Connection:
    """The connection, for a member whose role allows what is asked. One in another workspace is not found."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, needed)
    connection = db.get(Connection, _id(connection_id))
    if connection is None or connection.workspace_id != workspace:
        raise not_found()
    return connection


def _many(db: DbDep, settings: SettingsDep, found: list[Connection]) -> list[ConnectionOut]:
    """Connections with their latest test, their scope's size, their graph, their latest build and how many
    decisions are waiting: a fixed number of queries however many connections there are."""
    ids = [c.id for c in found]
    tested, chosen = connections.latest_tests(db, ids), scopes.chosen(db, ids)
    graphs, newest = builds.current(db, ids), builds.latest(db, ids)
    decided = decisions.snapshots(db, ids)
    at = now()

    def build(of: dict[uuid.UUID, GraphBuild], connection: Connection) -> BuildOut | None:
        return BuildOut.of(of[connection.id], at, settings.build_patience) if connection.id in of else None

    return [
        ConnectionOut.of(
            c,
            tested.get(c.id),
            at,
            settings.patience,
            len(chosen.get(c.id, [])),
            build(graphs, c),
            build(newest, c),
            # Both lists are kept sorted, so the same choice is the same list.
            graphs[c.id].scope == chosen.get(c.id, []) if c.id in graphs else None,
            # Against what the graph was built with; with no graph, every decision is still to be applied.
            decisions.waiting(decided[c.id], graphs[c.id].decisions if c.id in graphs else None),
        )
        for c in found
    ]


def _out(db: DbDep, settings: SettingsDep, connection: Connection) -> ConnectionOut:
    return _many(db, settings, [connection])[0]


@router.get("", response_model=ConnectionList, responses=_READ)
def list_connections(workspace_id: str, db: DbDep, user: UserDep, settings: SettingsDep) -> ConnectionList:
    """The workspace's connections by name, each with its latest test and its graph."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace)
    found = db.scalars(
        select(Connection).where(Connection.workspace_id == workspace).order_by(Connection.name, Connection.id)
    ).all()
    return ConnectionList(connections=_many(db, settings, list(found)))


@router.post("", response_model=ConnectionOut, status_code=201, responses=_CHANGE)
def add_connection(
    workspace_id: str, body: ConnectionCreateRequest, db: DbDep, user: UserDep, settings: SettingsDep, jobs: JobsDep
) -> ConnectionOut:
    """Add a connection and start its first test. It is saved whether or not the test can be started."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.EDITOR)
    at = now()
    connection = connections.create(db, settings, workspace_id=workspace, actor=user, at=at, **body.model_dump())
    test = connections.start_test(db, settings, connection, actor=user, at=at)
    db.commit()
    connections.send_test(db, jobs, test, at)
    return _out(db, settings, connection)


@router.get("/{connection_id}", response_model=ConnectionOut, responses=_READ)
def read_connection(
    workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> ConnectionOut:
    return _out(db, settings, _found(db, user, workspace_id, connection_id, Role.VIEWER))


@router.patch("/{connection_id}", response_model=ConnectionOut, responses=_CHANGE)
def change_connection(
    workspace_id: str,
    connection_id: str,
    body: ConnectionChangeRequest,
    db: DbDep,
    user: UserDep,
    settings: SettingsDep,
    jobs: JobsDep,
) -> ConnectionOut:
    """Change a connection. Anything but a new name alone starts a test of it as it now is."""
    connection = _found(db, user, workspace_id, connection_id, Role.EDITOR)
    at = now()
    try:
        changed, password_replaced = connections.change(
            db, settings, connection, actor=user, at=at, **body.model_dump(exclude_unset=True)
        )
        test = None
        if password_replaced or set(changed) - {"name"}:
            test = connections.start_test(db, settings, connection, actor=user, at=at)
    except ApiError:
        # The change may already be in the session when the test is refused
        # (one is still running): all of it is undone, not left for a later commit.
        db.rollback()
        raise
    db.commit()
    if test is not None:
        connections.send_test(db, jobs, test, at)
    return _out(db, settings, connection)


@router.delete(
    "/{connection_id}",
    status_code=204,
    responses=_READ | {403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def delete_connection(
    workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep, jobs: JobsDep
) -> Response:
    """Delete a connection. Its graph's files are removed by the builder, moments later."""
    connection = _found(db, user, workspace_id, connection_id, Role.EDITOR)
    connections.remove(db, settings, connection, actor=user, at=now())
    db.commit()
    connections.send_removal(jobs, connection.id)
    return Response(status_code=204)


@router.post("/{connection_id}/tests", response_model=ConnectionTestOut, status_code=202, responses=_CHANGE)
def test_connection(
    workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep, jobs: JobsDep
) -> ConnectionTestOut:
    """Start a test. The answer is the queued test; read the connection or its tests to see how it ends."""
    connection = _found(db, user, workspace_id, connection_id, Role.EDITOR)
    at = now()
    test = connections.start_test(db, settings, connection, actor=user, at=at)
    db.commit()
    if not connections.send_test(db, jobs, test, at):
        raise ApiError(503, "queue_unavailable", test.detail)
    return ConnectionTestOut.of(test, at, settings.patience)


@router.get("/{connection_id}/tests", response_model=ConnectionTestList, responses=_READ)
def list_tests(
    workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> ConnectionTestList:
    """The connection's tests, newest first."""
    connection = _found(db, user, workspace_id, connection_id, Role.VIEWER)
    found = db.scalars(
        select(ConnectionTest)
        .where(ConnectionTest.connection_id == connection.id)
        .order_by(ConnectionTest.requested_at.desc(), ConnectionTest.id)
        .limit(_TESTS_SHOWN)
    ).all()
    at = now()
    return ConnectionTestList(tests=[ConnectionTestOut.of(t, at, settings.patience) for t in found])


def _scope_out(db: DbDep, connection: Connection) -> ScopeOut:
    scope = db.get(Scope, connection.id)
    if scope is None:
        return ScopeOut(tables=[], changed_at=None, missing=[])
    missing = scopes.missing_from(db.get(Catalogue, connection.id), scope.tables)
    return ScopeOut(tables=scope.tables, changed_at=scope.changed_at, missing=missing)


@router.get("/{connection_id}/catalogue", response_model=CatalogueOut, responses=_READ)
def read_catalogue(workspace_id: str, connection_id: str, db: DbDep, user: UserDep) -> CatalogueOut:
    """The tables and views the connection's latest successful test could read: names and counts, no values."""
    connection = _found(db, user, workspace_id, connection_id, Role.VIEWER)
    catalogue = db.get(Catalogue, connection.id)
    if catalogue is None:
        return CatalogueOut(read_at=None, tables=[], truncated=False)
    return CatalogueOut(
        read_at=catalogue.read_at,
        tables=[
            ListedTable(
                name=t["name"],
                is_view=t["is_view"],
                columns=t["columns"],
                rows=t.get("rows"),
                rows_exact=bool(t.get("rows_exact")),
            )
            for t in catalogue.tables
        ],
        truncated=catalogue.truncated,
    )


@router.get("/{connection_id}/scope", response_model=ScopeOut, responses=_READ)
def read_scope(workspace_id: str, connection_id: str, db: DbDep, user: UserDep) -> ScopeOut:
    """The tables and views chosen for the connection, and any of them it no longer offers."""
    return _scope_out(db, _found(db, user, workspace_id, connection_id, Role.VIEWER))


@router.put("/{connection_id}/scope", response_model=ScopeOut, responses=_CHANGE)
def set_scope(workspace_id: str, connection_id: str, body: ScopeRequest, db: DbDep, user: UserDep) -> ScopeOut:
    """Choose the connection's tables and views. Every name must be one the connection offers."""
    connection = _found(db, user, workspace_id, connection_id, Role.EDITOR)
    connections.set_scope(db, connection, body.tables, actor=user, at=now())
    db.commit()
    return _scope_out(db, connection)


def _build(db: DbDep, connection: Connection, build_id: str) -> GraphBuild:
    """One of the connection's builds. A build of another connection is not found."""
    build = db.get(GraphBuild, _id(build_id))
    if build is None or build.connection_id != connection.id:
        raise not_found()
    return build


@router.get("/{connection_id}/builds", response_model=BuildList, responses=_READ)
def list_builds(workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep) -> BuildList:
    """The connection's builds, newest first."""
    connection = _found(db, user, workspace_id, connection_id, Role.VIEWER)
    found = db.scalars(
        select(GraphBuild)
        .where(GraphBuild.connection_id == connection.id)
        .order_by(GraphBuild.requested_at.desc(), GraphBuild.id)
        .limit(_BUILDS_SHOWN)
    ).all()
    at = now()
    return BuildList(builds=[BuildOut.of(b, at, settings.build_patience) for b in found])


@router.post("/{connection_id}/builds", response_model=BuildOut, status_code=202, responses=_CHANGE)
def start_build(
    workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep, jobs: JobsDep
) -> BuildOut:
    """Start a build of the connection's scope. The answer is the queued build; read it again to follow it."""
    connection = _found(db, user, workspace_id, connection_id, Role.EDITOR)
    at = now()
    build = connections.start_build(db, settings, connection, actor=user, at=at)
    db.commit()
    if not connections.send_build(db, jobs, build, at):
        raise ApiError(503, "queue_unavailable", build.detail)
    return BuildOut.of(build, at, settings.build_patience)


@router.get("/{connection_id}/builds/{build_id}", response_model=BuildOut, responses=_READ)
def read_build(
    workspace_id: str, connection_id: str, build_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> BuildOut:
    """One build: where it has got to, or how it ended and what it put in the graph."""
    connection = _found(db, user, workspace_id, connection_id, Role.VIEWER)
    return BuildOut.of(_build(db, connection, build_id), now(), settings.build_patience)


@router.post(
    "/{connection_id}/builds/{build_id}/cancel",
    response_model=BuildOut,
    responses=_READ | {403: {"model": ErrorResponse}},
)
def cancel_build(
    workspace_id: str, connection_id: str, build_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> BuildOut:
    """Ask for a build to stop. A queued one stops at once; a running one at its next step."""
    connection = _found(db, user, workspace_id, connection_id, Role.EDITOR)
    build = _build(db, connection, build_id)
    at = now()
    connections.cancel_build(db, connection, build, actor=user, at=at)
    db.commit()
    return BuildOut.of(build, at, settings.build_patience)
