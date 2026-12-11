"""Checks of whether a connection's tasks still return their results: the latest ones, starting one, and
following one (docs/product/R5.md).

Every member reads; editors and owners start a check. A check of a connection in another workspace is not
found. No route here returns a result row or a line of SQL: a check says how many tasks it found answering,
stale and not checked, and each task's own page says the rest.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from graph_task_factory.dal import data_checks as records
from graph_task_factory.dal.models import Connection, DataCheck, User
from graph_task_factory.server import access, data_checks
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, JobsDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import DataCheckList, DataCheckOut
from graph_task_factory.server.settings import Settings

router = APIRouter(prefix="/api/workspaces/{workspace_id}/connections/{connection_id}/data-checks", tags=["tasks"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
_CHANGE = _READ | {403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}}


def _id(text: str) -> uuid.UUID:
    try:
        return uuid.UUID(text)
    except ValueError:
        raise not_found() from None


def _connection(db: DbDep, user: UserDep, workspace_id: str, connection_id: str, needed: Role) -> Connection:
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, needed)
    connection = db.get(Connection, _id(connection_id))
    if connection is None or connection.workspace_id != workspace:
        raise not_found()
    return connection


def outs(db: DbDep, settings: Settings, checks: list[DataCheck]) -> list[DataCheckOut]:
    """Checks as they are returned: each with how it reads now and what it has found."""
    found = records.found(db, [check.id for check in checks])
    ids = {check.requested_by for check in checks if check.requested_by is not None}
    names = {u.id: u.name or u.email for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    out = []
    for check in checks:
        status, stopped = records.as_read(check, now(), settings.check_patience)
        counted = found[check.id]
        out.append(
            DataCheckOut(
                id=check.id,
                connection_id=check.connection_id,
                status=status,
                stopped=stopped,
                origin=check.origin,
                requested_by=names.get(check.requested_by) if check.requested_by else None,
                requested_at=check.requested_at,
                finished_at=check.finished_at,
                task_id=check.task_id,
                tasks=check.tasks,
                answers=counted.answers,
                stale=counted.stale,
                not_checked=counted.not_checked,
            )
        )
    return out


@router.get("", response_model=DataCheckList, responses=_READ)
def list_checks(
    workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> DataCheckList:
    """The connection's latest checks, the newest first, and whether one may start now."""
    connection = _connection(db, user, workspace_id, connection_id, Role.VIEWER)
    ready = data_checks.readiness(db, settings, connection, now())
    held = records.of_connections(db, [connection.id], 10)
    return DataCheckList(
        checks=outs(db, settings, held), can_start=ready.ready, code=ready.code, reason=ready.reason, tasks=ready.tasks
    )


@router.post("", response_model=DataCheckOut, status_code=202, responses=_CHANGE)
def start_check(
    workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep, jobs: JobsDep
) -> DataCheckOut:
    """Check all the connection's tasks again: run each one's reference SQL on the database as it is now. The
    answer is the queued check; read it again to follow it."""
    connection = _connection(db, user, workspace_id, connection_id, Role.EDITOR)
    at = now()
    check = data_checks.start(db, settings, connection, None, actor=user, at=at)
    db.commit()
    if not data_checks.send(db, jobs, check, at):
        raise ApiError(503, "queue_unavailable", check.stopped)
    return outs(db, settings, [check])[0]


@router.get("/{check_id}", response_model=DataCheckOut, responses=_READ)
def read_check(
    workspace_id: str, connection_id: str, check_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> DataCheckOut:
    """One check, to follow while it runs."""
    connection = _connection(db, user, workspace_id, connection_id, Role.VIEWER)
    check = records.one(db, connection.id, _id(check_id))
    if check is None:
        raise not_found()
    return outs(db, settings, [check])[0]
