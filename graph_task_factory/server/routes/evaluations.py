"""Evaluations: start one of a frozen version, list, read, cancel, carry on, download, compare two
(docs/product/R2.md).

Every member reads, compares and downloads; editors and owners start, cancel
and carry on. An evaluation of another workspace is not found.

What a solver's model wrote is returned as text. No route here returns a
result row, a task's reference SQL or a package's path: a task's question is
the one thing of its package that is shown, and it is what a solver was given.
"""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Response
from sqlalchemy import select

from graph_task_factory.dal import evaluations as records
from graph_task_factory.dal import task_sets as set_records
from graph_task_factory.dal.models import (
    Connection,
    Evaluation,
    GraphBuild,
    TaskRevision,
    TaskSet,
    TaskSetVersion,
    User,
)
from graph_task_factory.server import access, evaluations, tasks
from graph_task_factory.server import cost as cost_rules
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, FromApplication, JobsDep, ReaderDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found, path_number
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import (
    EvaluationAttemptOut,
    EvaluationAttemptSummary,
    EvaluationCompareOut,
    EvaluationCompareTaskOut,
    EvaluationDetailOut,
    EvaluationFormOut,
    EvaluationList,
    EvaluationOfferOut,
    EvaluationOut,
    EvaluationPairOut,
    EvaluationRequest,
    EvaluationSolverChoice,
    EvaluationSolverOut,
    EvaluationTaskDetailOut,
    EvaluationTaskOut,
    WorkCostOut,
)
from graph_task_factory.utils import task_package
from graph_task_factory.utils.solvers import WAYS_OF_SHOWING

router = APIRouter(prefix="/api/workspaces/{workspace_id}/evaluations", tags=["evaluations"])
version_router = APIRouter(
    prefix="/api/workspaces/{workspace_id}/task-sets/{set_id}/versions/{number}", tags=["evaluations"]
)

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
_CHANGE = _READ | {403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}}
# The most evaluations returned at once: enough history for a screen.
_SHOWN = 50


def _id(text: str) -> uuid.UUID:
    try:
        return uuid.UUID(text)
    except ValueError:
        raise not_found() from None


def _found(
    db: DbDep, user: UserDep, workspace_id: str, evaluation_id: str, needed: Role
) -> tuple[Evaluation, Connection]:
    """The evaluation and its connection, for a member whose role allows what is asked. Not found otherwise."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, needed)
    found = evaluations.of_workspace(db, workspace, _id(evaluation_id))
    if found is None:
        raise not_found()
    return found


def _version(
    db: DbDep, user: UserDep, workspace_id: str, set_id: str, number: str, needed: Role
) -> tuple[TaskSet, Connection, TaskSetVersion]:
    """A set's version and its connection, for a member whose role allows what is asked."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, needed)
    found = db.get(TaskSet, _id(set_id))
    connection = db.get(Connection, found.connection_id) if found is not None else None
    if found is None or connection is None or connection.workspace_id != workspace:
        raise not_found()
    wanted = path_number(number)
    version = set_records.version(db, found.id, wanted) if wanted is not None else None
    if version is None:
        raise not_found()
    return found, connection, version


def _outs(db: DbDep, settings: SettingsDep, found: list[Evaluation]) -> dict[uuid.UUID, dict[str, object]]:
    """What is shown of each evaluation, by its id: one question to the database for each kind of thing."""
    if not found:
        return {}

    def got(model: type, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, object]:
        wanted = {i for i in ids if i is not None}
        return {row.id: row for row in db.scalars(select(model).where(model.id.in_(wanted)))} if wanted else {}

    connections = got(Connection, {e.connection_id for e in found})
    versions = got(TaskSetVersion, {e.version_id for e in found})
    graphs = got(GraphBuild, {e.build_id for e in found})
    people = got(User, {e.requested_by for e in found})
    figures = records.figures(db, found)
    progress = records.progress(db, [e.id for e in found])
    at, outs = now(), {}
    for e in found:
        version, person, graph = versions[e.version_id], people.get(e.requested_by), graphs.get(e.build_id)
        outs[e.id] = {
            "id": e.id,
            "connection_id": e.connection_id,
            "connection_name": connections[e.connection_id].name,
            "set_id": version.set_id,
            "set_name": version.set_name,
            "version": version.number,
            "fingerprint": version.fingerprint,
            "status": records.as_read(e, at, settings.run_patience),
            "stage": e.stage,
            "stopped": e.stopped,
            "cancel_requested": e.cancel_requested,
            "requested_at": e.requested_at,
            # A person whose account is gone is not named; the evaluation stands. One who left the workspace still is.
            "requested_by": (person.name or person.email) if person is not None else None,
            "started_at": e.claimed_at,
            "finished_at": e.finished_at,
            "graph_built_at": graph.finished_at if graph is not None else None,
            "solvers": [
                EvaluationSolverOut(
                    number=n, **named, solved=figures[e.id][n].solved, attempted=figures[e.id][n].attempted
                )
                for n, named in enumerate(e.solvers)
            ],
            # Until its tasks are stored an evaluation knows only how many the version holds.
            "tasks": progress[e.id].tasks or version.task_count,
            "judged": progress[e.id].judged,
            "not_judged": progress[e.id].not_judged,
            "pending": progress[e.id].pending if progress[e.id].tasks else version.task_count,
        }
    return outs


def _detail(db: DbDep, settings: SettingsDep, evaluation: Evaluation) -> EvaluationDetailOut:
    found = evaluations.whole(db, evaluation)
    results = []
    for item in found.items:
        standing = found.standing.get(item.place)
        results.append(
            EvaluationTaskOut(
                place=item.place,
                task_id=item.task_id,
                title=item.title,
                shape=item.shape,
                difficulty=item.difficulty,
                standing=standing.status if standing else "pending",
                reason=standing.reason if standing else "",
                attempts=[
                    EvaluationAttemptSummary(solver=n, solved=a.solved, outcome=a.outcome)
                    for n, a in sorted(found.attempts.get(item.place, {}).items())
                ],
            )
        )
    spent = cost_rules.of_record(db, settings, "evaluation", evaluation.id)
    return EvaluationDetailOut(
        **_outs(db, settings, [evaluation])[evaluation.id], results=results, cost=WorkCostOut(**spent)
    )


@router.get("", response_model=EvaluationList, responses=_READ)
def list_evaluations(
    workspace_id: str,
    db: DbDep,
    user: UserDep,
    settings: SettingsDep,
    connection: str | None = None,
    task_set: str | None = None,
    version: int | None = None,
) -> EvaluationList:
    """The workspace's evaluations, newest first; of one connection, or of one version of a set, when named."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.VIEWER)
    wanted = select(Connection.id).where(Connection.workspace_id == workspace)
    if connection is not None:
        wanted = wanted.where(Connection.id == _id(connection))
    of_version = None
    if task_set is not None and version is not None:
        # The set is one of this workspace's, or it is no set: a list is never narrowed by another's.
        of_set = db.get(TaskSet, _id(task_set))
        ours = of_set is not None and db.scalar(wanted.where(Connection.id == of_set.connection_id)) is not None
        frozen = set_records.version(db, of_set.id, version) if ours and 0 < version < 10**8 else None
        if frozen is None:
            return EvaluationList(evaluations=[])
        of_version = frozen.id
    found = records.of_connections(db, list(db.scalars(wanted)), _SHOWN, of_version)
    outs = _outs(db, settings, found)
    return EvaluationList(evaluations=[EvaluationOut(**outs[e.id]) for e in found])


@version_router.get("/evaluation-form", response_model=EvaluationFormOut, responses=_READ)
def read_form(
    workspace_id: str, set_id: str, number: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> EvaluationFormOut:
    """What the form to evaluate this version starts with, and whether an evaluation may start now."""
    _, connection, version = _version(db, user, workspace_id, set_id, number, Role.VIEWER)
    ready = evaluations.readiness(db, settings, connection, now())
    models = ready.models
    return EvaluationFormOut(
        can_start=ready.ready,
        code=ready.code,
        reason=ready.reason,
        ways=list(WAYS_OF_SHOWING),
        max_solvers=records.MAX_SOLVERS,
        solvers=[EvaluationSolverChoice(**s) for s in evaluations.default_solvers(models)] if models else [],
        offers=[
            EvaluationOfferOut(provider=o.provider, local=o.local, models=list(o.models), problem=o.problem)
            for _, o in sorted(models.offers.items())
        ]
        if models
        else [],
        local_only=bool(models and models.settings.local_only),
        tasks=version.task_count,
        graph_built_at=ready.graph.finished_at if ready.graph is not None else None,
    )


@version_router.post(
    "/evaluations",
    response_model=EvaluationDetailOut,
    status_code=202,
    responses=_CHANGE | {422: {"model": ErrorResponse}},
)
def start_evaluation(
    workspace_id: str,
    set_id: str,
    number: str,
    body: EvaluationRequest,
    db: DbDep,
    user: UserDep,
    settings: SettingsDep,
    jobs: JobsDep,
) -> EvaluationDetailOut:
    """Give this version to the solvers named. The answer is the queued evaluation; read it again to follow it."""
    found, connection, version = _version(db, user, workspace_id, set_id, number, Role.EDITOR)
    at = now()
    solvers = [s.model_dump() for s in body.solvers]
    evaluation = evaluations.start(db, settings, connection, found, version, solvers, actor=user, at=at)
    db.commit()
    if not evaluations.send(db, jobs, evaluation, at):
        raise ApiError(503, "queue_unavailable", evaluation.stopped)
    return _detail(db, settings, evaluation)


@router.get("/{evaluation_id}", response_model=EvaluationDetailOut, responses=_READ)
def read_evaluation(
    workspace_id: str, evaluation_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> EvaluationDetailOut:
    """One evaluation: how it stands, each solver's figures, and each task with each attempt's outcome."""
    evaluation, _ = _found(db, user, workspace_id, evaluation_id, Role.VIEWER)
    return _detail(db, settings, evaluation)


@router.get("/{evaluation_id}/tasks/{place}", response_model=EvaluationTaskDetailOut, responses=_READ)
def read_task(
    workspace_id: str, evaluation_id: str, place: str, db: DbDep, user: UserDep, reader: ReaderDep
) -> EvaluationTaskDetailOut:
    """One task's attempts in full: the SQL each solver's model wrote and the tables it was shown, with the
    question every solver was given. A task is named by its place in the version."""
    evaluation, _ = _found(db, user, workspace_id, evaluation_id, Role.VIEWER)
    found = evaluations.whole(db, evaluation)
    item = next((i for i in found.items if i.place == path_number(place)), None)
    if item is None:
        raise not_found()
    question, problem = None, ""
    revision = db.get(TaskRevision, item.revision_id)
    try:
        read = tasks.package(reader, revision) if revision is not None else tasks.Read(None, "Its record is gone.")
        question, problem = (read.value.question, "") if read.value is not None else (None, read.problem)  # type: ignore[attr-defined]
    except ApiError as e:
        # The attempts are in the platform's own records and are returned all the same.
        problem = e.message
    standing = found.standing.get(item.place)
    return EvaluationTaskDetailOut(
        place=item.place,
        task_id=item.task_id,
        title=item.title,
        question=question,
        question_problem=problem,
        standing=standing.status if standing else "pending",
        reason=standing.reason if standing else "",
        attempts=[
            EvaluationAttemptOut(
                solver=n,
                solved=a.solved,
                outcome=a.outcome,
                sql=a.sql,
                tables_shown=list(a.shown),
                reference_tables_shown=a.covered,
                provider=a.provider,
                model=a.model,
                decided_at=a.decided_at,
            )
            for n, a in sorted(found.attempts.get(item.place, {}).items())
        ],
    )


@router.post(
    "/{evaluation_id}/cancel", response_model=EvaluationDetailOut, responses=_READ | {403: {"model": ErrorResponse}}
)
def cancel_evaluation(
    workspace_id: str, evaluation_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> EvaluationDetailOut:
    """Ask for an evaluation to stop. One that is queued or interrupted stops at once; a running one before its
    next question. What was decided is kept; a cancelled evaluation is not compared."""
    evaluation, connection = _found(db, user, workspace_id, evaluation_id, Role.EDITOR)
    evaluations.cancel(db, settings, connection, evaluation, actor=user, at=now())
    db.commit()
    return _detail(db, settings, evaluation)


@router.post("/{evaluation_id}/carry-on", response_model=EvaluationDetailOut, status_code=202, responses=_CHANGE)
def carry_evaluation_on(
    workspace_id: str, evaluation_id: str, db: DbDep, user: UserDep, settings: SettingsDep, jobs: JobsDep
) -> EvaluationDetailOut:
    """Carry on an evaluation that was interrupted, or one that stopped at the workspace's limit, from what it
    stored. It asks nothing it already has an answer to. A stopped one is refused while the limit still stops it."""
    evaluation, connection = _found(db, user, workspace_id, evaluation_id, Role.EDITOR)
    at = now()
    if evaluation.status == "stopped":
        evaluations.resume(db, settings, connection, evaluation, actor=user, at=at)
        db.commit()
        if not evaluations.send(db, jobs, evaluation, at):
            raise ApiError(503, "queue_unavailable", evaluation.stopped)
        return _detail(db, settings, evaluation)
    evaluations.carry_on(db, settings, jobs, connection, evaluation, actor=user, at=at)
    db.commit()
    return _detail(db, settings, evaluation)


@router.get(
    "/{evaluation_id}/download",
    response_class=Response,
    dependencies=[FromApplication],
    responses=_READ | {200: {"content": {"application/json": {}}, "description": "evaluation.json"}},
)
def download_evaluation(workspace_id: str, evaluation_id: str, db: DbDep, user: UserDep) -> Response:
    """An evaluation's results as one file: each solver's figures and every attempt with its SQL. It holds no
    reference SQL and no result rows. The download is recorded."""
    evaluation, connection = _found(db, user, workspace_id, evaluation_id, Role.VIEWER)
    found = evaluations.whole(db, evaluation)
    figures = records.figures(db, [evaluation])[evaluation.id]
    content = evaluations.export(found, found.version.set_name, connection, figures)
    evaluations.downloaded(db, connection, found, actor=user, at=now())
    db.commit()
    name = f"{task_package.slug(found.version.set_name)}-v{found.version.number}-evaluation-{str(evaluation.id)[:8]}"
    return Response(
        content=json.dumps(content, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{name}.json"', "Cache-Control": "no-store"},
    )


@router.get(
    "/{evaluation_id}/compare/{other_id}",
    response_model=EvaluationCompareOut,
    responses=_READ | {409: {"model": ErrorResponse}},
)
def compare_evaluations(
    workspace_id: str, evaluation_id: str, other_id: str, db: DbDep, user: UserDep, settings: SettingsDep
) -> EvaluationCompareOut:
    """Two finished evaluations of the same version, side by side. Any other pair is refused, saying why."""
    first, _ = _found(db, user, workspace_id, evaluation_id, Role.VIEWER)
    second, _ = _found(db, user, workspace_id, other_id, Role.VIEWER)
    evaluations.comparable(first, second)
    one, two = evaluations.whole(db, first), evaluations.whole(db, second)
    counted, left_out = evaluations.pairs(one, two)
    outs = _outs(db, settings, [first, second])

    def solved(of: evaluations.Whole, place: int) -> list[bool | None]:
        made = of.attempts.get(place, {})
        return [made[n].solved if n in made else None for n in range(len(of.evaluation.solvers))]

    return EvaluationCompareOut(
        first=EvaluationOut(**outs[first.id]),
        second=EvaluationOut(**outs[second.id]),
        same_graph=first.build_id == second.build_id,
        left_out=left_out,
        pairs=[
            EvaluationPairOut(
                first=p.first,
                second=p.second,
                both=p.both,
                first_only=p.first_only,
                second_only=p.second_only,
                neither=p.neither,
            )
            for p in counted
        ],
        tasks=[
            EvaluationCompareTaskOut(
                place=item.place,
                task_id=item.task_id,
                title=item.title,
                first_standing=one.standing[item.place].status if item.place in one.standing else "pending",
                second_standing=two.standing[item.place].status if item.place in two.standing else "pending",
                first=solved(one, item.place),
                second=solved(two, item.place),
            )
            for item in one.items
        ],
    )
