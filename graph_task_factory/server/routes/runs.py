"""Runs: whether one may start and what it would send, start, list, read, cancel, carry on (docs/platform/P5.md).

Every member reads; editors and owners start, cancel and carry on. A run of a
connection in another workspace is not found, and neither is a run asked for
under a connection that is not its own.

What a model wrote (a task's title, question and SQL) is returned as text. No
route here returns a result: an accepted task's expected result is in its
package, which is not read here.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from graph_task_factory.dal import runs as records
from graph_task_factory.dal import tasks as task_records
from graph_task_factory.dal import workspace_settings
from graph_task_factory.dal.models import Connection, Run, RunTask
from graph_task_factory.server import access, model_settings, runs
from graph_task_factory.server import cost as cost_rules
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, JobsDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import (
    RunDefaults,
    RunDetailOut,
    RunGraphOut,
    RunList,
    RunOut,
    RunReadinessOut,
    RunRequest,
    RunRoleOut,
    RunTaskOut,
    WorkCostOut,
)

router = APIRouter(prefix="/api/workspaces/{workspace_id}/connections/{connection_id}/runs", tags=["runs"])
workspace_router = APIRouter(prefix="/api/workspaces/{workspace_id}/runs", tags=["runs"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
_CHANGE = _READ | {403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}}
# The most runs returned at once, of a connection and of a workspace: enough history for a screen.
_RUNS_SHOWN = 20
_WORKSPACE_RUNS_SHOWN = 50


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


def _run(db: DbDep, connection: Connection, run_id: str) -> Run:
    """One of the connection's runs. A run of another connection is not found."""
    run = db.get(Run, _id(run_id))
    if run is None or run.connection_id != connection.id:
        raise not_found()
    return run


def _detail(db: DbDep, settings: SettingsDep, connection: Connection, run: Run) -> RunDetailOut:
    tasks = records.tasks(db, run.id)
    counted: dict[str, int] = {}
    for task in tasks:
        counted[task.status] = counted.get(task.status, 0) + 1
    fields = RunOut.fields(run, connection, counted, now(), settings.run_patience)
    became = task_records.by_run_task(db, [t.id for t in tasks if t.status == "accepted"])

    def out(row: RunTask) -> RunTaskOut:
        entry = became.get(row.id)
        return RunTaskOut.of(row, entry.task.id if entry else None, entry.standing if entry else None)

    spent = cost_rules.of_record(db, settings, "run", run.id, accepted=counted.get("accepted", 0))
    return RunDetailOut(**fields, tasks=[out(t) for t in tasks], cost=WorkCostOut(**spent))


@workspace_router.get("", response_model=RunList, responses=_READ)
def list_workspace_runs(workspace_id: str, db: DbDep, user: UserDep, settings: SettingsDep) -> RunList:
    """The workspace's runs, of every connection, newest first."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.VIEWER)
    connections = {c.id: c for c in db.scalars(select(Connection).where(Connection.workspace_id == workspace))}
    found = records.of_connections(db, list(connections), _WORKSPACE_RUNS_SHOWN)
    counted, at = records.counts(db, [r.id for r in found]), now()
    return RunList(
        runs=[
            RunOut.of(r, connections[r.connection_id], counted.get(r.id, {}), at, settings.run_patience) for r in found
        ]
    )


@router.get("/readiness", response_model=RunReadinessOut, responses=_READ)
def read_readiness(
    workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> RunReadinessOut:
    """Whether a run may start now, and what one would send: which model does each role, whether its prompts
    leave this installation, and what of the graph can and cannot reach a model."""
    connection = _connection(db, user, workspace_id, connection_id, Role.VIEWER)
    ready = runs.readiness(db, settings, connection, now())
    chosen = workspace_settings.run_settings(db, connection.workspace_id)
    report = (ready.graph.report or {}) if ready.graph is not None else {}
    counts = report.get("counts") or {}
    return RunReadinessOut(
        can_start=ready.ready,
        code=ready.code,
        reason=ready.reason,
        max_tasks=settings.max_run_tasks,
        roles=[
            RunRoleOut(role=role, provider=m.provider, model=m.model, local=m.local, chosen=m.chosen)
            for role in runs.ROLES
            if (m := ready.models.get(role)) is not None
        ],
        graph=RunGraphOut(
            snapshot=ready.graph.snapshot,
            tables=int(counts.get("tables", 0)),
            columns=int(counts.get("columns", 0)),
            values=int(counts.get("values", 0)),
            personal_columns=sum(
                int(report.get(k, 0)) for k in ("personal_by_name", "personal_by_values", "personal_by_person")
            ),
        )
        if ready.graph is not None
        else None,
        names_kept=ready.personal.hide_names,
        defaults=RunDefaults(**model_settings.run_defaults(chosen, settings.max_run_tasks)),
        local_only=chosen.local_only,
    )


@router.get("", response_model=RunList, responses=_READ)
def list_runs(workspace_id: str, connection_id: str, db: DbDep, user: UserDep, settings: SettingsDep) -> RunList:
    """The connection's runs, newest first."""
    connection = _connection(db, user, workspace_id, connection_id, Role.VIEWER)
    found = records.of_connection(db, connection.id, _RUNS_SHOWN)
    counted, at = records.counts(db, [r.id for r in found]), now()
    return RunList(runs=[RunOut.of(r, connection, counted.get(r.id, {}), at, settings.run_patience) for r in found])


@router.post("", response_model=RunDetailOut, status_code=202, responses=_CHANGE | {422: {"model": ErrorResponse}})
def start_run(
    workspace_id: str,
    connection_id: str,
    body: RunRequest,
    db: DbDep,
    user: UserDep,
    settings: SettingsDep,
    jobs: JobsDep,
) -> RunDetailOut:
    """Start a run. The answer is the queued run; read it again to follow it."""
    connection = _connection(db, user, workspace_id, connection_id, Role.EDITOR)
    if body.count > settings.max_run_tasks:
        raise ApiError(422, "too_many_tasks", f"A run can be asked for at most {settings.max_run_tasks} tasks.")
    # Each shape once, in the order the engine names them, so that the same choices are the same run.
    shapes = [s for s in ("filter", "join", "aggregate", "ranking") if s in body.shapes]
    asked = {"count": body.count, "shapes": shapes, "max_joins": body.max_joins, "repairs": body.repairs}
    at = now()
    own = {role: (m.model_dump() if m is not None else None) for role, m in body.models.items()}
    run = runs.start(db, settings, connection, asked, body.seed, actor=user, at=at, own_models=own)
    db.commit()
    if not runs.send(db, jobs, run, at):
        raise ApiError(503, "queue_unavailable", run.stopped)
    return _detail(db, settings, connection, run)


@router.get("/{run_id}", response_model=RunDetailOut, responses=_READ)
def read_run(
    workspace_id: str, connection_id: str, run_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> RunDetailOut:
    """One run: where it has got to, what proposing found, and every task with its attempts."""
    connection = _connection(db, user, workspace_id, connection_id, Role.VIEWER)
    return _detail(db, settings, connection, _run(db, connection, run_id))


@router.post("/{run_id}/cancel", response_model=RunDetailOut, responses=_READ | {403: {"model": ErrorResponse}})
def cancel_run(
    workspace_id: str, connection_id: str, run_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> RunDetailOut:
    """Ask for a run to stop. One that is queued or interrupted stops at once; a running one before its next
    attempt at a task. The tasks already decided are kept."""
    connection = _connection(db, user, workspace_id, connection_id, Role.EDITOR)
    run = _run(db, connection, run_id)
    runs.cancel(db, settings, connection, run, actor=user, at=now())
    db.commit()
    return _detail(db, settings, connection, run)


@router.post("/{run_id}/carry-on", response_model=RunDetailOut, status_code=202, responses=_CHANGE)
def carry_run_on(
    workspace_id: str,
    connection_id: str,
    run_id: str,
    db: DbDep,
    user: UserDep,
    settings: SettingsDep,
    jobs: JobsDep,
) -> RunDetailOut:
    """Carry on a run that was interrupted, or one that stopped at the workspace's limit, from what it stored.

    An interrupted one still reads as interrupted until a runner takes it. A
    stopped one is refused while the limit still stops it.
    """
    connection = _connection(db, user, workspace_id, connection_id, Role.EDITOR)
    run = _run(db, connection, run_id)
    at = now()
    if run.status == "stopped":
        runs.resume(db, settings, connection, run, actor=user, at=at)
        db.commit()
        if not runs.send(db, jobs, run, at):
            raise ApiError(503, "queue_unavailable", run.stopped)
        return _detail(db, settings, connection, run)
    runs.carry_on(db, settings, jobs, connection, run, actor=user, at=at)
    db.commit()
    return _detail(db, settings, connection, run)
