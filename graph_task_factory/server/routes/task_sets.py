"""Task sets: the workspace's sets, one set with its tasks, and changing a set (docs/product/R1.md).

Every member reads. Editors and owners make a set, rename it, delete it, and
add and remove tasks. A set of a connection in another workspace is not found.

A set is a working list. What an evaluation is given is a frozen version of
one, which is made by the next part of this slice.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import select

from graph_task_factory.dal import builds, data_checks
from graph_task_factory.dal import task_sets as records
from graph_task_factory.dal import tasks as task_records
from graph_task_factory.dal.models import Connection, TaskSet, TaskSetVersion, User
from graph_task_factory.server import access, task_sets
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, FromApplication, ReaderDep, UserDep
from graph_task_factory.server.errors import ErrorResponse, not_found, path_number
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import (
    Blocker,
    FreezeRequest,
    TaskSetAddRequest,
    TaskSetChangeRequest,
    TaskSetCheckItem,
    TaskSetCheckOut,
    TaskSetCreateRequest,
    TaskSetList,
    TaskSetOut,
    TaskSetSummary,
    TaskSetVersionItemOut,
    TaskSetVersionOut,
    TaskSetVersionSummary,
    TaskSummaryOut,
)
from graph_task_factory.server.routes.tasks import reviewers, summary
from graph_task_factory.utils import task_package

router = APIRouter(prefix="/api/workspaces/{workspace_id}/task-sets", tags=["task sets"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
_CHANGE = _READ | {403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}


def _id(text: str) -> uuid.UUID:
    try:
        return uuid.UUID(text)
    except ValueError:
        raise not_found() from None


def _found(db: DbDep, user: UserDep, workspace_id: str, set_id: str, needed: Role) -> tuple[TaskSet, Connection]:
    """The set and its connection, for a member whose role allows what is asked. Not found for anyone else."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, needed)
    found = db.get(TaskSet, _id(set_id))
    connection = db.get(Connection, found.connection_id) if found is not None else None
    if found is None or connection is None or connection.workspace_id != workspace:
        raise not_found()
    return found, connection


def _summary(found: TaskSet, connection: Connection, held: int, latest: int | None) -> dict[str, object]:
    return {
        "latest_version": latest,
        "id": found.id,
        "connection_id": connection.id,
        "connection_name": connection.name,
        "name": found.name,
        "note": found.note,
        "tasks": held,
        "created_at": found.created_at,
        "changed_at": found.changed_at,
    }


def _out(db: DbDep, found: TaskSet, connection: Connection) -> TaskSetOut:
    items = records.items(db, found.id)
    names = reviewers(db, [entry.review for entry in items])
    frozen = records.versions(db, [found.id]).get(found.id, [])
    people = _people(db, [v.frozen_by for v in frozen])
    checks = data_checks.standing_of(db, [entry.revision.id for entry in items])
    stale = [entry.task.id for entry in records.stale(db, found.id, items)]
    return TaskSetOut(
        **_summary(found, connection, len(items), frozen[0].number if frozen else None),
        items=[TaskSummaryOut(**summary(entry, connection, names, checks)) for entry in items],
        blockers=[Blocker(**b) for b in task_sets.blockers(items, stale)],
        notes=[Blocker(**n) for n in task_sets.notes(db, connection, items, stale)],
        max_tasks=records.MAX_TASKS,
        versions=[_version(v, people) for v in frozen],
    )


def _people(db: DbDep, ids: list[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    return {u.id: u.name or u.email for u in db.scalars(select(User).where(User.id.in_(wanted)))}


def _version(version: TaskSetVersion, people: dict[uuid.UUID, str]) -> TaskSetVersionSummary:
    return TaskSetVersionSummary(
        number=version.number,
        note=version.note,
        tasks=version.task_count,
        fingerprint=version.fingerprint,
        frozen_at=version.frozen_at,
        # A person whose account is gone is not named; the version stands. One who left the workspace still is.
        frozen_by=people.get(version.frozen_by) if version.frozen_by else None,
    )


@router.get("", response_model=TaskSetList, responses=_READ)
def list_sets(workspace_id: str, db: DbDep, user: UserDep) -> TaskSetList:
    """The workspace's task sets, the most recently changed first."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.VIEWER)
    connections = {c.id: c for c in db.scalars(select(Connection).where(Connection.workspace_id == workspace))}
    listed = records.of_connections(db, list(connections))
    frozen = records.versions(db, [s.id for s, _ in listed])

    def latest(set_id: uuid.UUID) -> int | None:
        return frozen[set_id][0].number if set_id in frozen else None

    return TaskSetList(
        sets=[TaskSetSummary(**_summary(s, connections[s.connection_id], n, latest(s.id))) for s, n in listed]
    )


@router.post("", response_model=TaskSetOut, status_code=201, responses=_CHANGE)
def create_set(workspace_id: str, body: TaskSetCreateRequest, db: DbDep, user: UserDep) -> TaskSetOut:
    """Make an empty set for one of the workspace's connections."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.EDITOR)
    connection = db.get(Connection, body.connection_id)
    if connection is None or connection.workspace_id != workspace:
        raise not_found()
    made = task_sets.create(db, connection, body.name, body.note, actor=user, at=now())
    db.commit()
    return _out(db, made, connection)


@router.get("/{set_id}", response_model=TaskSetOut, responses=_READ)
def read_set(workspace_id: str, set_id: str, db: DbDep, user: UserDep) -> TaskSetOut:
    """A set: its tasks with how each stands in review, and what stops it being frozen."""
    found, connection = _found(db, user, workspace_id, set_id, Role.VIEWER)
    return _out(db, found, connection)


@router.patch("/{set_id}", response_model=TaskSetOut, responses=_CHANGE)
def change_set(workspace_id: str, set_id: str, body: TaskSetChangeRequest, db: DbDep, user: UserDep) -> TaskSetOut:
    """Rename a set, or change its note."""
    found, connection = _found(db, user, workspace_id, set_id, Role.EDITOR)
    task_sets.change(db, connection, found, body.name, body.note, actor=user, at=now())
    db.commit()
    return _out(db, found, connection)


@router.delete("/{set_id}", status_code=204, responses=_CHANGE | {409: {"model": ErrorResponse}})
def delete_set(workspace_id: str, set_id: str, db: DbDep, user: UserDep) -> Response:
    """Delete a set that was never frozen. Its tasks are untouched. A set with a version is kept."""
    found, connection = _found(db, user, workspace_id, set_id, Role.EDITOR)
    task_sets.delete(db, connection, found, actor=user, at=now())
    db.commit()
    return Response(status_code=204)


@router.put("/{set_id}/tasks", response_model=TaskSetOut, responses=_CHANGE)
def add_tasks(workspace_id: str, set_id: str, body: TaskSetAddRequest, db: DbDep, user: UserDep) -> TaskSetOut:
    """Add approved tasks of the set's connection. All of them, or none: a refusal says how many and why."""
    found, connection = _found(db, user, workspace_id, set_id, Role.EDITOR)
    task_sets.add(db, connection, found, body.task_ids, actor=user, at=now())
    db.commit()
    return _out(db, found, connection)


@router.delete("/{set_id}/tasks/{task_id}", response_model=TaskSetOut, responses=_CHANGE)
def remove_task(workspace_id: str, set_id: str, task_id: str, db: DbDep, user: UserDep) -> TaskSetOut:
    """Take a task out of a set. The task itself is untouched."""
    found, connection = _found(db, user, workspace_id, set_id, Role.EDITOR)
    if not task_sets.take_out(db, connection, found, _id(task_id), actor=user, at=now()):
        raise not_found()
    db.commit()
    return _out(db, found, connection)


@router.get("/{set_id}/check", response_model=TaskSetCheckOut, responses=_READ | {503: {"model": ErrorResponse}})
def check_set(workspace_id: str, set_id: str, db: DbDep, user: UserDep, reader: ReaderDep) -> TaskSetCheckOut:
    """Look at the set's tasks before freezing: can each package be read, and has its data changed as far as
    the graph knows. Changes nothing."""
    found, connection = _found(db, user, workspace_id, set_id, Role.VIEWER)
    checked = task_sets.check(db, reader, connection, records.items(db, found.id))
    graph = builds.current(db, [connection.id]).get(connection.id)
    return TaskSetCheckOut(
        tasks=[
            TaskSetCheckItem(
                task_id=c.task_id, readable=not c.problem, problem=c.problem, data_state=c.data_state, detail=c.detail
            )
            for c in checked
        ],
        graph_built_at=graph.finished_at if graph is not None else None,
    )


def _version_out(db: DbDep, found: TaskSet, connection: Connection, version: TaskSetVersion) -> TaskSetVersionOut:
    held = records.version_items(db, version.id)
    stands = task_records.by_ids(db, [i.task_id for i in held])
    return TaskSetVersionOut(
        **_version(version, _people(db, [version.frozen_by])).model_dump(),
        set_id=found.id,
        set_name=version.set_name,
        set_name_now=found.name,
        connection_id=connection.id,
        connection_name=connection.name,
        items=[
            TaskSetVersionItemOut(
                place=i.place,
                task_id=i.task_id,
                title=i.title,
                shape=i.shape,
                difficulty=i.difficulty,
                revision=i.revision_number,
                result_fingerprint=i.result_hash,
                content_fingerprint=i.content_hash,
                data_state=i.data_state,
                standing_now=stands[i.task_id].standing,
                current_revision=stands[i.task_id].task.current_revision,
            )
            for i in held
            if i.task_id in stands
        ],
    )


@router.post(
    "/{set_id}/freeze",
    response_model=TaskSetVersionOut,
    status_code=201,
    responses=_CHANGE | {409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def freeze_set(
    workspace_id: str, set_id: str, body: FreezeRequest, db: DbDep, user: UserDep, reader: ReaderDep
) -> TaskSetVersionOut:
    """Freeze the set as it stands: its next version, which never changes. Refused, saying which tasks and why,
    while the set is empty, a task is not approved, or a task's package cannot be read."""
    found, connection = _found(db, user, workspace_id, set_id, Role.EDITOR)
    version = task_sets.freeze(db, reader, connection, found, body.note, actor=user, at=now())
    db.commit()
    return _version_out(db, found, connection, version)


def _a_version(db: DbDep, found: TaskSet, number: str) -> TaskSetVersion:
    wanted = path_number(number)
    version = records.version(db, found.id, wanted) if wanted is not None else None
    if version is None:
        raise not_found()
    return version


@router.get("/{set_id}/versions/{number}", response_model=TaskSetVersionOut, responses=_READ)
def read_version(workspace_id: str, set_id: str, number: str, db: DbDep, user: UserDep) -> TaskSetVersionOut:
    """A frozen version: its tasks as they were frozen, in order, and how each task stands now."""
    found, connection = _found(db, user, workspace_id, set_id, Role.VIEWER)
    return _version_out(db, found, connection, _a_version(db, found, number))


@router.get(
    "/{set_id}/versions/{number}/download",
    response_class=Response,
    dependencies=[FromApplication],
    responses=_READ
    | {
        200: {"content": {"application/zip": {}}, "description": "The version's packages and version.json."},
        409: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
def download_version(
    workspace_id: str, set_id: str, number: str, db: DbDep, user: UserDep, reader: ReaderDep
) -> Response:
    """A version's packages with `version.json`, as one archive. It holds reference SQL and result rows. Each
    package is checked against the version's record; one missing or changed fails the download."""
    found, connection = _found(db, user, workspace_id, set_id, Role.VIEWER)
    version = _a_version(db, found, number)
    frozen_by = _people(db, [version.frozen_by]).get(version.frozen_by) if version.frozen_by else None
    held = task_sets.download(db, reader, connection, found, version, frozen_by, actor=user, at=now())
    db.commit()
    name = f"{task_package.slug(version.set_name)}-v{version.number}"
    return Response(
        content=held,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}.zip"', "Cache-Control": "no-store"},
    )


@router.get(
    "/{set_id}/versions/{number}/export",
    response_class=Response,
    dependencies=[FromApplication],
    responses=_READ
    | {
        200: {"content": {"application/zip": {}}, "description": "The version as benchmark-style records."},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
def export_version(
    workspace_id: str,
    set_id: str,
    number: str,
    db: DbDep,
    user: UserDep,
    reader: ReaderDep,
    format: Annotated[Literal["records", "bird", "spider"], Query()] = "records",  # noqa: A002
    sql: Annotated[bool, Query()] = True,
    results: Annotated[bool, Query()] = True,
    db_id: Annotated[str, Query(max_length=200)] = "",
) -> Response:
    """A version as benchmark-style records, in one archive: one record for each task, the expected results in
    a file of their own, a description of the tables, and what the export is and what was left out of it.

    With `sql=false` no record has a field for the reference SQL; with `results=false` there is no result and
    no hash of one. `db_id` is the one name for the database in the export; left empty, the database's own.
    """
    found, connection = _found(db, user, workspace_id, set_id, Role.VIEWER)
    version = _a_version(db, found, number)
    asked = {"format": format, "sql": sql, "results": results, "db_id": db_id}
    held, choices = task_sets.export(db, reader, connection, found, version, asked, actor=user, at=now())
    db.commit()
    name = f"{task_package.slug(version.set_name)}-v{version.number}-{choices.suffix}"
    return Response(
        content=held,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}.zip"', "Cache-Control": "no-store"},
    )
