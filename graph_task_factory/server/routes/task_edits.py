"""Editing a task: the form, submitting an edit, following it, its revisions, comparing two, restoring one
(docs/product/R3.md).

Every member reads edits, revisions and comparisons; editors and owners submit,
withdraw and restore. A task of a connection in another workspace is not
found, and neither is an edit or a revision of another task.

A revision in full carries its reference SQL and the first rows of its
expected result, as a task's page does. An edit carries what a person typed
and each check's sentence, never a result row.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from graph_task_factory.dal import data_checks as check_records
from graph_task_factory.dal import task_edits as records
from graph_task_factory.dal import tasks as task_records
from graph_task_factory.dal.models import Task, TaskEdit, TaskRevision, User
from graph_task_factory.server import cost as cost_rules
from graph_task_factory.server import data_checks, task_edits, tasks
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, JobsDep, ReaderDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found, path_number
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.data_checks import outs as check_outs
from graph_task_factory.server.routes.schemas import (
    DataCheckOut,
    TaskCompareLineOut,
    TaskCompareOut,
    TaskCurrentOut,
    TaskEditFormOut,
    TaskEditList,
    TaskEditModelOut,
    TaskEditOut,
    TaskEditRequest,
    TaskRevisionList,
    TaskRevisionOut,
    TaskRevisionSummary,
    WorkCostOut,
)
from graph_task_factory.server.routes.tasks import found_task, reviewers, reviews_of
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils.checks import HARD_CHECK_NAMES

router = APIRouter(prefix="/api/workspaces/{workspace_id}/tasks/{task_id}", tags=["tasks"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 503: {"model": ErrorResponse}}
_CHANGE = _READ | {403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}}


def _number(text: str) -> int:
    """A revision's number from a path. Anything that is not one names no revision."""
    number = path_number(text)
    if number is None:
        raise not_found()
    return number


def _names(db: DbDep, ids: list[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    """Each person's name, or their email where they gave none. Someone who has since left the workspace is
    still named on the work they did in it, as the audit log names them; one whose account is gone is not."""
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    return {u.id: u.name or u.email for u in db.scalars(select(User).where(User.id.in_(wanted)))}


def _edit(edit: TaskEdit, settings: Settings, names: dict[uuid.UUID, str]) -> TaskEditOut:
    status, outcome, reason = records.as_read(edit, now(), settings.edit_patience)
    return TaskEditOut(
        id=edit.id,
        kind=edit.kind,
        from_revision=edit.from_revision,
        title=edit.title,
        question=edit.question,
        sql=edit.sql,
        status=status,
        outcome=outcome,
        failed_check=edit.failed_check,
        reason=reason,
        checks=edit.checks,
        solver_runs=[
            {"run": r.get("run"), "provider": r.get("provider", ""), "model": r.get("model", ""), "sql": r.get("sql")}
            | {"outcome": r.get("outcome", "")}
            for r in edit.solver_runs
        ],
        revision=edit.revision,
        requested_by=names.get(edit.requested_by) if edit.requested_by else None,
        requested_at=edit.requested_at,
        claimed_at=edit.claimed_at,
        finished_at=edit.finished_at,
    )


def _standing(db: DbDep, revision: TaskRevision) -> str:
    made = task_records.reviews(db, revision.id)
    if not made:
        return task_records.WAITING
    return task_records.APPROVED if made[0].decision == "approved" else task_records.REJECTED


def _origins(db: DbDep, revisions: list[TaskRevision]) -> dict[uuid.UUID | None, str]:
    """What made each revision that an edit made: "edited", or "revalidated". By the edit's id."""
    ids = [r.edit_id for r in revisions if r.edit_id is not None]
    if not ids:
        return {}
    found = db.scalars(select(TaskEdit).where(TaskEdit.id.in_(ids)))
    return {edit.id: "revalidated" if edit.kind == "revalidation" else "edited" for edit in found}


def _summary(db: DbDep, task: Task, revision: TaskRevision, names: dict[uuid.UUID, str]) -> dict[str, object]:
    origins = _origins(db, [revision])
    return {
        "number": revision.number,
        "current": revision.number == task.current_revision,
        "title": revision.title,
        "shape": revision.shape,
        "difficulty": revision.difficulty,
        "tables": list(revision.tables),
        "origin": origins.get(revision.edit_id, "edited" if revision.number > 1 else "generated"),
        "made_by": names.get(revision.made_by) if revision.made_by else None,
        "created_at": revision.created_at,
        "left_outline": revision.left_outline,
        "refused_before": revision.refused_before,
        "refused_by_solvers": revision.refused_by_solvers,
        "standing": _standing(db, revision),
        "result_fingerprint": revision.result_hash,
    }


def _revisions(db: DbDep, task: Task) -> TaskRevisionList:
    held, history = records.revisions(db, task.id), records.history(db, task.id)
    names = _names(db, [r.made_by for r in held] + [h.by for h in history])
    return TaskRevisionList(
        current=task.current_revision,
        revisions=[TaskRevisionSummary(**_summary(db, task, r, names)) for r in held],
        history=[
            TaskCurrentOut(revision=h.revision, was=h.was, why=h.why, by=names.get(h.by) if h.by else None, at=h.at)
            for h in history
        ],
    )


def _revision(db: DbDep, task: Task, number: str) -> TaskRevision:
    found = records.revision(db, task.id, _number(number))
    if found is None:
        raise not_found()
    return found


def _in_full(db: DbDep, reader: ReaderDep, task: Task, revision: TaskRevision) -> TaskRevisionOut:
    made = task_records.reviews(db, revision.id)
    names = reviewers(db, made) | _names(db, [revision.made_by])
    package = tasks.package(reader, revision)
    return TaskRevisionOut(
        **_summary(db, task, revision, names),
        snapshot=revision.snapshot,
        package=package.value,
        package_problem=package.problem,
        reviews=reviews_of(revision.number, made, names),
    )


@router.get("/edit-form", response_model=TaskEditFormOut, responses=_READ)
def edit_form(
    workspace_id: str, task_id: str, db: DbDep, user: UserDep, settings: SettingsDep, reader: ReaderDep
) -> TaskEditFormOut:
    """What an edit of this task starts from, what it will be checked with, and whether one may be
    submitted now."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.VIEWER)
    ready = task_edits.readiness(db, settings, connection, entry.task, now())
    package = tasks.package(reader, entry.revision)
    code, reason = ready.code, ready.reason
    if package.value is None and not code:
        code, reason = "package_unreadable", "This task's package cannot be read, so there is nothing to edit."
    roles = ready.models.roles if ready.models is not None else {}
    under_way = ready.under_way
    return TaskEditFormOut(
        revision=entry.revision.number,
        title=package.value.title if package.value is not None else None,
        question=package.value.question if package.value is not None else None,
        sql=package.value.sql if package.value is not None else None,
        package_problem=package.problem,
        can_submit=not code,
        code=code,
        reason=reason,
        under_way=_edit(under_way, settings, _names(db, [under_way.requested_by])) if under_way is not None else None,
        models=[
            TaskEditModelOut(role=role, provider=roles[role].provider, model=roles[role].model, local=roles[role].local)
            for role in task_edits.EDIT_ROLES
            if role in roles and roles[role].model
        ],
        checks=list(HARD_CHECK_NAMES),
        max_title=records.MAX_TITLE,
        max_question=records.MAX_QUESTION,
        max_sql=records.MAX_SQL,
    )


@router.post("/edits", response_model=TaskEditOut, status_code=202, responses=_CHANGE | {422: {"model": ErrorResponse}})
def submit_edit(
    workspace_id: str,
    task_id: str,
    body: TaskEditRequest,
    db: DbDep,
    user: UserDep,
    settings: SettingsDep,
    jobs: JobsDep,
    reader: ReaderDep,
) -> TaskEditOut:
    """Ask for the task to become this title, question and SQL. The answer is the queued edit; read it again
    to follow it. The task changes only if every check passes."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.EDITOR)
    at = now()
    current = tasks.package(reader, entry.revision).value
    edit = task_edits.submit(db, settings, connection, entry.task, current, body.model_dump(), actor=user, at=at)
    db.commit()
    if not task_edits.send(db, jobs, edit, at):
        raise ApiError(503, "queue_unavailable", edit.reason)
    return _edit(edit, settings, _names(db, [edit.requested_by]))


@router.get("/edits", response_model=TaskEditList, responses=_READ)
def list_edits(workspace_id: str, task_id: str, db: DbDep, user: UserDep, settings: SettingsDep) -> TaskEditList:
    """The task's edits, newest first: those that became revisions, those the checks refused, with the check
    and its sentence, and those that could not be checked."""
    entry, _ = found_task(db, user, workspace_id, task_id, Role.VIEWER)
    held = records.of_task(db, entry.task.id)
    names = _names(db, [e.requested_by for e in held])
    return TaskEditList(edits=[_edit(e, settings, names) for e in held])


def _found_edit(db: DbDep, task: Task, edit_id: str) -> TaskEdit:
    try:
        wanted = uuid.UUID(edit_id)
    except ValueError:
        raise not_found() from None
    edit = records.one(db, task.id, wanted)
    if edit is None:
        raise not_found()
    return edit


@router.get("/edits/{edit_id}", response_model=TaskEditOut, responses=_READ)
def read_edit(
    workspace_id: str, task_id: str, edit_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> TaskEditOut:
    """One edit, to follow while it is checked."""
    entry, _ = found_task(db, user, workspace_id, task_id, Role.VIEWER)
    edit = _found_edit(db, entry.task, edit_id)
    spent = WorkCostOut(**cost_rules.of_record(db, settings, "edit", edit.id))
    return _edit(edit, settings, _names(db, [edit.requested_by])).model_copy(update={"cost": spent})


@router.post("/edits/{edit_id}/withdraw", response_model=TaskEditOut, responses=_CHANGE)
def withdraw_edit(
    workspace_id: str, task_id: str, edit_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> TaskEditOut:
    """Take back an edit that is still waiting for the runner. One being checked runs to its end."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.EDITOR)
    edit = _found_edit(db, entry.task, edit_id)
    task_edits.withdraw(db, connection, entry.task, edit, actor=user, at=now())
    db.commit()
    db.refresh(edit)
    return _edit(edit, settings, _names(db, [edit.requested_by]))


@router.get("/revisions", response_model=TaskRevisionList, responses=_READ)
def list_revisions(workspace_id: str, task_id: str, db: DbDep, user: UserDep) -> TaskRevisionList:
    """The task's revisions, the newest first, and which of them was the task as it stands when."""
    entry, _ = found_task(db, user, workspace_id, task_id, Role.VIEWER)
    return _revisions(db, entry.task)


@router.get("/revisions/{number}", response_model=TaskRevisionOut, responses=_READ)
def read_revision(
    workspace_id: str, task_id: str, number: str, db: DbDep, user: UserDep, reader: ReaderDep
) -> TaskRevisionOut:
    """One revision in full, current or not: its package with the first rows of its result, and its reviews."""
    entry, _ = found_task(db, user, workspace_id, task_id, Role.VIEWER)
    return _in_full(db, reader, entry.task, _revision(db, entry.task, number))


@router.get("/revisions/{number}/compare/{other}", response_model=TaskCompareOut, responses=_READ)
def compare_revisions(
    workspace_id: str, task_id: str, number: str, other: str, db: DbDep, user: UserDep, reader: ReaderDep
) -> TaskCompareOut:
    """Two revisions of this task side by side, with what differs between them."""
    entry, _ = found_task(db, user, workspace_id, task_id, Role.VIEWER)
    a, b = _revision(db, entry.task, number), _revision(db, entry.task, other)
    first, second = _in_full(db, reader, entry.task, a), _in_full(db, reader, entry.task, b)
    found = task_edits.compare(a, b, first.package, second.package)
    return TaskCompareOut(
        a=first,
        b=second,
        title_changed=found.title,
        question_changed=found.question,
        sql_changed=found.sql,
        tables_changed=found.tables,
        outline_changed=found.outline,
        same_result=found.same_result,
        sql_lines=[TaskCompareLineOut(side=line.side, text=line.text) for line in found.sql_lines],
    )


@router.post("/revisions/{number}/restore", response_model=TaskRevisionList, responses=_CHANGE)
def restore_revision(
    workspace_id: str, task_id: str, number: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> TaskRevisionList:
    """Make this revision the task as it stands again. Nothing is checked and no revision is added: it is the
    package that passed then, and it stands in review as it was reviewed."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.EDITOR)
    task_edits.restore(db, settings, connection, entry.task, _number(number), actor=user, at=now())
    db.commit()
    db.refresh(entry.task)
    return _revisions(db, entry.task)


@router.post(
    "/data-check", response_model=DataCheckOut, status_code=202, responses=_CHANGE | {503: {"model": ErrorResponse}}
)
def check_task_data(
    workspace_id: str, task_id: str, db: DbDep, user: UserDep, settings: SettingsDep, jobs: JobsDep
) -> DataCheckOut:
    """Check this one task again: run its reference SQL on the database as it is now. The answer is the queued
    check; the task's page says what it found."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.EDITOR)
    at = now()
    check = data_checks.start(db, settings, connection, entry.task, actor=user, at=at)
    db.commit()
    if not data_checks.send(db, jobs, check, at):
        raise ApiError(503, "queue_unavailable", check.stopped)
    return check_outs(db, settings, [check])[0]


@router.post("/revalidation", response_model=TaskEditOut, status_code=202, responses=_CHANGE)
def revalidate_task(
    workspace_id: str,
    task_id: str,
    db: DbDep,
    user: UserDep,
    settings: SettingsDep,
    jobs: JobsDep,
    reader: ReaderDep,
) -> TaskEditOut:
    """Re-validate a stale task: its own title, question and SQL go through the nine checks on the data as it
    is now. If every one passes, the task's next revision holds the result its SQL returns now, and waits for
    review. The answer is the queued edit; it is followed as an edit is."""
    entry, connection = found_task(db, user, workspace_id, task_id, Role.EDITOR)
    at = now()
    stale = entry.revision.id in check_records.stale_among(db, [entry.revision.id])
    current = tasks.package(reader, entry.revision).value if stale else None
    edit = task_edits.revalidate(db, settings, connection, entry.task, current, stale, actor=user, at=at)
    db.commit()
    if not task_edits.send(db, jobs, edit, at):
        raise ApiError(503, "queue_unavailable", edit.reason)
    return _edit(edit, settings, _names(db, [edit.requested_by]))
