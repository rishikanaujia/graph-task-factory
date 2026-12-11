"""Accepted tasks: the workspace's list, one task in full, reviewing, and downloading (docs/platform/P6.md).

Every member reads and downloads; editors and owners review. A task of a
connection in another workspace is not found.

A download is the packages as they are on disk, in one archive. It holds
reference SQL and result rows, so each one writes an audit entry.

A task in full carries its reference SQL and the first rows of its expected
result: values from the customer's database, for the people of the workspace
that connected it. The list carries neither.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import select

from graph_task_factory.dal import data_checks, task_edits, task_sets
from graph_task_factory.dal import tasks as records
from graph_task_factory.dal.models import Connection, DataCheck, TaskDataCheck, TaskEdit, TaskReview, User
from graph_task_factory.dal.tasks import Listed
from graph_task_factory.server import access, tasks
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, FromApplication, ReaderDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import (
    ChangedTableOut,
    TaskCountsOut,
    TaskDataCheckOut,
    TaskDataCountsOut,
    TaskList,
    TaskOut,
    TaskReviewedOut,
    TaskReviewOut,
    TaskReviewRequest,
    TaskSetRef,
    TaskSummaryOut,
)

router = APIRouter(prefix="/api/workspaces/{workspace_id}/tasks", tags=["tasks"])
connection_router = APIRouter(prefix="/api/workspaces/{workspace_id}/connections/{connection_id}/tasks", tags=["tasks"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 503: {"model": ErrorResponse}}
_ARCHIVE = _READ | {
    200: {"content": {"application/zip": {}}, "description": "The packages, as one zip archive."},
    409: {"model": ErrorResponse},
}
# The most tasks in one page of the list, and how many when none is asked for.
MAX_PAGE, PAGE = 100, 50
Standing = Literal["waiting", "approved", "rejected"]


def _id(text: str) -> uuid.UUID:
    try:
        return uuid.UUID(text)
    except ValueError:
        raise not_found() from None


def _connections(db: DbDep, workspace: uuid.UUID) -> dict[uuid.UUID, Connection]:
    return {c.id: c for c in db.scalars(select(Connection).where(Connection.workspace_id == workspace))}


def reviewers(db: DbDep, reviews: list[TaskReview | None]) -> dict[uuid.UUID, str]:
    """The name of each person who made one of the reviews: their name, or their email where they gave none."""
    ids = {r.reviewed_by for r in reviews if r is not None and r.reviewed_by is not None}
    if not ids:
        return {}
    return {u.id: u.name or u.email for u in db.scalars(select(User).where(User.id.in_(ids)))}


def summary(
    entry: Listed,
    connection: Connection,
    names: dict[uuid.UUID, str],
    checks: dict[uuid.UUID, TaskDataCheck] | None = None,
) -> dict[str, object]:
    """A task as a list shows it. `checks` is each revision's latest check that learned something; a revision
    not among them is not checked."""
    review = entry.review
    check = (checks or {}).get(entry.revision.id)
    return {
        "data": check.standing if check is not None else records.DATA_NOT_CHECKED,
        "data_checked_at": check.checked_at if check is not None else None,
        "id": entry.task.id,
        "connection_id": connection.id,
        "connection_name": connection.name,
        "run_id": entry.task.run_id,
        "title": entry.task.title,
        "shape": entry.task.shape,
        "difficulty": entry.task.difficulty,
        "tables": list(entry.task.tables),
        "revision": entry.revision.number,
        "standing": entry.standing,
        "created_at": entry.task.created_at,
        "reviewed_at": review.reviewed_at if review is not None else None,
        # A person whose account is gone is not named; the review stands. One who left the workspace still is.
        "reviewed_by": names.get(review.reviewed_by) if review is not None and review.reviewed_by else None,
    }


@router.get("", response_model=TaskList, responses=_READ)
def list_tasks(
    workspace_id: str,
    db: DbDep,
    user: UserDep,
    standing: Annotated[Standing | None, Query()] = None,
    connection: Annotated[str | None, Query(max_length=64)] = None,
    shape: Annotated[str | None, Query(max_length=40)] = None,
    difficulty: Annotated[str | None, Query(max_length=40)] = None,
    data: Annotated[Literal["answers", "stale", "not_checked"] | None, Query()] = None,
    offset: Annotated[int, Query(ge=0, le=1_000_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = PAGE,
) -> TaskList:
    """The workspace's accepted tasks, newest first: all of them, or those at one standing, of one connection,
    of one shape or one difficulty. With how many stand at each of waiting, approved and rejected."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.VIEWER)
    connections = _connections(db, workspace)
    wanted = list(connections)
    if connection is not None:
        # A connection of another workspace, or none at all: no task of it is here.
        wanted = [c for c in wanted if str(c) == connection]
    found, total = records.listed(
        db, wanted, standing=standing, shape=shape, difficulty=difficulty, data=data, limit=limit, offset=offset
    )
    names = reviewers(db, [entry.review for entry in found])
    checks = data_checks.standing_of(db, [entry.revision.id for entry in found])
    return TaskList(
        tasks=[TaskSummaryOut(**summary(e, connections[e.task.connection_id], names, checks)) for e in found],
        total=total,
        counts=TaskCountsOut(**records.counts(db, list(connections))),
        data_counts=TaskDataCountsOut(**records.data_counts(db, list(connections))),
    )


def _origin(db: DbDep, entry: Listed) -> str:
    """What made the revision: a run, a person's edit, or a re-validation."""
    if entry.revision.edit_id is None:
        return "generated"
    edit = db.get(TaskEdit, entry.revision.edit_id)
    return "revalidated" if edit is not None and edit.kind == "revalidation" else "edited"


def data_check_out(check: TaskDataCheck, origins: dict[uuid.UUID, str]) -> TaskDataCheckOut:
    return TaskDataCheckOut(
        standing=check.standing,
        reason=check.reason,
        changed=[ChangedTableOut(table=str(c["table"]), how=str(c["how"])) for c in check.changed],
        checked_at=check.checked_at,
        origin=origins.get(check.check_id, "person"),
    )


def data_of(db: DbDep, entry: Listed) -> tuple[dict[uuid.UUID, TaskDataCheck], list[TaskDataCheckOut]]:
    """A revision's standing, for its summary, and every check of it, the latest first."""
    held = data_checks.history(db, entry.revision.id)
    origins = {}
    if held:
        found = db.scalars(select(DataCheck).where(DataCheck.id.in_({c.check_id for c in held})))
        origins = {check.id: check.origin for check in found}
    return data_checks.standing_of(db, [entry.revision.id]), [data_check_out(c, origins) for c in held]


def found_task(db: DbDep, user: UserDep, workspace_id: str, task_id: str, needed: Role) -> tuple[Listed, Connection]:
    """The task and its connection, for a member whose role allows what is asked. Not found for anyone else."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, needed)
    entry = records.one(db, _id(task_id))
    connection = db.get(Connection, entry.task.connection_id) if entry is not None else None
    if entry is None or connection is None or connection.workspace_id != workspace:
        raise not_found()
    return entry, connection


def _reviews(entry: Listed, made: list[TaskReview], names: dict[uuid.UUID, str]) -> list[TaskReviewOut]:
    return reviews_of(entry.revision.number, made, names)


def reviews_of(revision: int, made: list[TaskReview], names: dict[uuid.UUID, str]) -> list[TaskReviewOut]:
    """The reviews of one revision, as they are returned."""
    return [
        TaskReviewOut(
            number=r.number,
            revision=revision,
            decision=r.decision,
            reason=r.reason,
            note=r.note,
            reviewed_by=names.get(r.reviewed_by) if r.reviewed_by else None,
            reviewed_at=r.reviewed_at,
        )
        for r in made
    ]


def _zip(held: bytes, name: str) -> Response:
    """An archive as a file to keep. Its name is made here, of letters, digits and hyphens."""
    return Response(
        content=held,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}.zip"', "Cache-Control": "no-store"},
    )


@router.get("/{task_id}", response_model=TaskOut, responses=_READ)
def read_task(workspace_id: str, task_id: str, db: DbDep, user: UserDep, reader: ReaderDep) -> TaskOut:
    """One task: its record, what its package holds with the first rows of its result, how the tables and
    joins it uses stand in the graph now, and every review of it."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.VIEWER)
    made = records.reviews(db, entry.revision.id)
    names = reviewers(db, [*made, entry.review])
    stands, checked = data_of(db, entry)
    package = tasks.package(reader, entry.revision)
    if package.value is None:
        graph = tasks.Read(None, "The task's package could not be read, so there is nothing to compare.")
    else:
        graph = tasks.graph(db, reader, connection, package.value)
    return TaskOut(
        **summary(entry, connection, names, stands),
        data_check=next((c for c in checked if c.standing != records.DATA_NOT_CHECKED), None),
        data_checks=checked,
        result_fingerprint=entry.revision.result_hash,
        snapshot=entry.revision.snapshot,
        package=package.value,
        package_problem=package.problem,
        graph=graph.value,
        graph_problem=graph.problem,
        reviews=_reviews(entry, made, names),
        rejection_reasons=list(records.REJECTION_REASONS),
        sets=[TaskSetRef(id=s.id, name=s.name) for s in task_sets.holding(db, [entry.task.id]).get(entry.task.id, [])],
        revisions=len(task_edits.revisions(db, entry.task.id)),
        edited=entry.revision.edit_id is not None,
        origin=_origin(db, entry),
        left_outline=entry.revision.left_outline,
        refused_before=entry.revision.refused_before,
        refused_by_solvers=entry.revision.refused_by_solvers,
    )


@router.put(
    "/{task_id}/review",
    response_model=TaskReviewedOut,
    responses=_READ | {403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def review_task(workspace_id: str, task_id: str, body: TaskReviewRequest, db: DbDep, user: UserDep) -> TaskReviewedOut:
    """Approve or reject the named revision of a task. The review becomes the task's standing; earlier ones are
    kept. It changes nothing about whether the task is valid: that was decided by running queries."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.EDITOR)
    tasks.review(db, connection, entry, body.model_dump(), actor=user, at=now())
    db.commit()
    entry = records.one(db, entry.task.id) or entry
    made = records.reviews(db, entry.revision.id)
    names = reviewers(db, [*made, entry.review])
    stands = data_checks.standing_of(db, [entry.revision.id])
    return TaskReviewedOut(**summary(entry, connection, names, stands), reviews=_reviews(entry, made, names))


@router.get("/{task_id}/download", response_class=Response, responses=_ARCHIVE, dependencies=[FromApplication])
def download_task(workspace_id: str, task_id: str, db: DbDep, user: UserDep, reader: ReaderDep) -> Response:
    """The task's package as an archive: its question, reference SQL, expected result and evidence."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.VIEWER)
    held = tasks.archive(db, reader, connection, [entry], one=True, actor=user, at=now())
    db.commit()
    return _zip(held, f"task-{str(entry.task.id)[:8]}")


@connection_router.get("/download", response_class=Response, responses=_ARCHIVE, dependencies=[FromApplication])
def download_approved(workspace_id: str, connection_id: str, db: DbDep, user: UserDep, reader: ReaderDep) -> Response:
    """The packages of the connection's approved tasks, as one archive with a list of them."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.VIEWER)
    connection = db.get(Connection, _id(connection_id))
    if connection is None or connection.workspace_id != workspace:
        raise not_found()
    approved, total = records.listed(db, [connection.id], standing=records.APPROVED, limit=tasks.MAX_ARCHIVE)
    if total == 0:
        raise ApiError(409, "nothing_to_download", "This connection has no approved task yet.")
    if total > tasks.MAX_ARCHIVE:
        raise ApiError(
            409,
            "too_many_to_download",
            f"At most {tasks.MAX_ARCHIVE:,} tasks can be downloaded at once; there are {total:,}.",
        )
    held = tasks.archive(db, reader, connection, approved, one=False, actor=user, at=now())
    db.commit()
    return _zip(held, f"approved-tasks-{str(connection.id)[:8]}")
