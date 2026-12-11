"""Evaluations in the application: when one may start, starting, stopping, carrying on, comparing, downloading.

An evaluation gives a frozen version to solvers (docs/product/R2.md). What it
is and how it lives is in `dal/evaluations.py`; the runner carries it out. Here
is what a person may ask for and what each asking records.

**It starts only from a graph that is what the workspace decided,** by the
rule a run starts by (`server/runs.py`, `graph_not_as_decided`): the graph is
what a solver is shown. A run and an evaluation of one connection may go on
together, since both only read; two evaluations may not.

**Two evaluations are compared only when both finished and both are of the
same version** (SET-4). Every figure is over the tasks judged; a comparison's
are over the tasks judged in both.

Nothing here returns a result row or a task's reference SQL. What a solver's
model wrote is returned as text.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, evaluations, task_sets, workspace_settings
from graph_task_factory.dal.models import (
    Connection,
    Evaluation,
    EvaluationAttempt,
    EvaluationTask,
    GraphBuild,
    TaskSet,
    TaskSetVersion,
    TaskSetVersionItem,
    User,
)
from graph_task_factory.server import audit, model_settings
from graph_task_factory.server import cost as cost_rules
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.jobs import Jobs, JobsUnavailable
from graph_task_factory.server.runs import graph_not_as_decided
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils.jobs import EVALUATE
from graph_task_factory.utils.solvers import WAYS_OF_SHOWING


@dataclass(frozen=True)
class Readiness:
    """Whether an evaluation of a connection's version may start now."""

    # Empty when one may start. Otherwise one word and a sentence saying what to do.
    code: str = ""
    reason: str = ""
    graph: GraphBuild | None = None
    models: model_settings.Models | None = None

    @property
    def ready(self) -> bool:
        return not self.code


def readiness(db: Db, settings: Settings, connection: Connection, at: datetime) -> Readiness:
    """Why an evaluation of this connection may not start now, or that it may. Reads only."""
    graph = builds.current(db, [connection.id]).get(connection.id)
    models = model_settings.models(db, connection.workspace_id)
    found = {"graph": graph, "models": models}
    if "solver" not in models.roles:
        return Readiness(
            "no_runner",
            "No service that asks models has started on this installation, so it is not known which models "
            "a solver could use.",
            **found,
        )
    stale = graph_not_as_decided(db, connection, graph, workspace_settings.personal_data(db, connection.workspace_id))
    if stale is not None:
        return Readiness(*stale, **found)
    latest = evaluations.of_connections(db, [connection.id], 1)
    if latest and evaluations.unfinished(latest[0]):
        if evaluations.as_read(latest[0], at, settings.run_patience) == evaluations.INTERRUPTED:
            return Readiness(
                "evaluation_interrupted",
                "An evaluation of this connection was interrupted. Carry it on, or cancel it.",
                **found,
            )
        return Readiness("already_evaluating", "An evaluation of this connection is already under way.", **found)
    # Its solvers are chosen when it is started, and their prices are looked at then; here, only the limit.
    over = cost_rules.stops(db, settings, connection.workspace_id, at)
    if over is not None:
        return Readiness(*over, **found)
    return Readiness(**found)


def default_solvers(models: model_settings.Models) -> list[dict[str, str]]:
    """What the form starts with: each way of showing, on the workspace's solver model."""
    solver = models.roles.get("solver")
    if solver is None or not solver.model:
        return []
    return [{"show": show, "provider": solver.provider, "model": solver.model} for show in WAYS_OF_SHOWING]


def _details(connection: Connection, evaluation: Evaluation) -> dict[str, Any]:
    return {"id": str(connection.id), "evaluation": str(evaluation.id)}


def start(
    db: Db,
    settings: Settings,
    connection: Connection,
    found: TaskSet,
    version: TaskSetVersion,
    solvers: list[dict[str, str]],
    *,
    actor: User,
    at: datetime,
) -> Evaluation:
    """Add a queued evaluation and its audit entry. Does not commit. Refused, with the reason, when one may
    not start or its solvers cannot be used."""
    ready = readiness(db, settings, connection, at)
    if not ready.ready or ready.graph is None or ready.models is None:
        raise ApiError(409, ready.code, ready.reason)
    try:
        evaluations.check_solvers(solvers)
        # Fixed now: the runner uses exactly these, and one that has gone fails the evaluation.
        named = model_settings.for_solvers(ready.models, solvers)
        cost_rules.refuse_if_stopped(db, settings, connection.workspace_id, at, named)
        evaluation = evaluations.start(db, connection.id, version.id, ready.graph.id, named, actor.id, at)
    except evaluations.EvaluationError as e:
        raise ApiError(422, "invalid_solvers", str(e)) from e
    except evaluations.AlreadyEvaluating as e:
        raise ApiError(409, "already_evaluating", "An evaluation of this connection is already under way.") from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="evaluation.started",
        workspace_id=connection.workspace_id,
        target=found.name,
        details=_details(connection, evaluation)
        | {
            "task_set": str(found.id),
            "version": version.number,
            "fingerprint": version.fingerprint,
            "solvers": [f"{s['show']}: {s['provider']} {s['model']}" for s in named],
        },
    )
    return evaluation


def send(db: Db, jobs: Jobs, evaluation: Evaluation, at: datetime) -> bool:
    """Hand a committed evaluation to the runner. If that cannot be done, mark it failed, commit, and return
    False."""
    try:
        jobs.send(EVALUATE, str(evaluation.id))
        return True
    except JobsUnavailable:
        said = "The evaluation could not be started: the job queue is not answering."
        evaluations.fail_unstarted(db, evaluation, at, said)
        db.commit()
        db.refresh(evaluation)
        return False


def cancel(
    db: Db, settings: Settings, connection: Connection, evaluation: Evaluation, *, actor: User, at: datetime
) -> None:
    """Ask for an evaluation to stop, with its audit entry. Does not commit. Nothing happens to one that has
    ended."""
    if not evaluations.unfinished(evaluation):
        return
    evaluations.cancel(db, evaluation, at, settings.run_patience)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="evaluation.cancelled",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details=_details(connection, evaluation),
    )


def resume(
    db: Db, settings: Settings, connection: Connection, evaluation: Evaluation, *, actor: User, at: datetime
) -> None:
    """Put an evaluation that stopped at the workspace's limit back in the queue, with its audit entry. Does
    not commit, and does not send it: the caller commits, then sends."""
    cost_rules.refuse_if_stopped(db, settings, connection.workspace_id, at, evaluation.solvers)
    try:
        resumed = evaluations.resume(db, evaluation)
    except evaluations.AlreadyEvaluating as e:
        raise ApiError(
            409,
            "already_evaluating",
            "Another evaluation of this connection is under way. Carry this one on when it ends.",
        ) from e
    if not resumed:
        raise ApiError(
            409, "not_stopped", "Only an evaluation that was interrupted or stopped at the limit is carried on."
        )
    audit.record(
        db,
        at=at,
        actor=actor,
        action="evaluation.carried_on",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details=_details(connection, evaluation) | {"after": "stopped at the limit"},
    )


def carry_on(
    db: Db,
    settings: Settings,
    jobs: Jobs,
    connection: Connection,
    evaluation: Evaluation,
    *,
    actor: User,
    at: datetime,
) -> None:
    """Send an interrupted evaluation to the runner again, with its audit entry. Does not commit.

    Only one that is interrupted. The runner claims it, so sending it twice is
    sending it once.
    """
    interrupted = evaluations.as_read(evaluation, at, settings.run_patience) == evaluations.INTERRUPTED
    if not interrupted or evaluation.cancel_requested:
        raise ApiError(409, "not_interrupted", "Only an evaluation that was interrupted can be carried on.")
    try:
        jobs.send(EVALUATE, str(evaluation.id))
    except JobsUnavailable as e:
        raise ApiError(
            503, "queue_unavailable", "The evaluation could not be carried on: the job queue is not answering."
        ) from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="evaluation.carried_on",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details=_details(connection, evaluation),
    )


@dataclass(frozen=True)
class Whole:
    """One evaluation with everything stored of it: the version's tasks, each one's standing, every attempt."""

    evaluation: Evaluation
    version: TaskSetVersion
    items: list[TaskSetVersionItem]
    # By the task's place in the version. A place with no entry has not been stored yet.
    standing: dict[int, EvaluationTask] = field(default_factory=dict)
    # By the task's place, then by the solver's place in the evaluation's list.
    attempts: dict[int, dict[int, EvaluationAttempt]] = field(default_factory=dict)


def whole(db: Db, evaluation: Evaluation) -> Whole:
    version = db.get(TaskSetVersion, evaluation.version_id)
    if version is None:
        # Cannot be: an evaluation goes when its version goes. Said rather than assumed.
        raise ApiError(404, "not_found", "Not found.")
    attempts: dict[int, dict[int, EvaluationAttempt]] = {}
    for attempt in evaluations.attempts(db, evaluation.id):
        attempts.setdefault(attempt.place, {})[attempt.solver] = attempt
    return Whole(
        evaluation,
        version,
        task_sets.version_items(db, version.id),
        {t.place: t for t in evaluations.tasks(db, evaluation.id)},
        attempts,
    )


def comparable(first: Evaluation, second: Evaluation) -> None:
    """Raise unless these two can be compared: two different evaluations, both finished, of one version."""
    if first.id == second.id:
        raise ApiError(409, "not_comparable", "An evaluation is not compared with itself.")
    if first.version_id != second.version_id:
        raise ApiError(
            409,
            "not_comparable",
            "These two evaluations are of different versions. Only two of the same version are compared: "
            "they are of the same tasks.",
        )
    if first.status != "finished" or second.status != "finished":
        raise ApiError(
            409, "not_comparable", "Only evaluations that went to their end are compared. One of these did not."
        )


@dataclass(frozen=True)
class Pair:
    """One solver of each of two evaluations, over the tasks judged in both."""

    first: int
    second: int
    both: int
    first_only: int
    second_only: int
    neither: int


def pairs(first: Whole, second: Whole) -> tuple[list[Pair], int]:
    """Every pair of one solver from each, counted over the tasks judged in both evaluations; and how many
    tasks were left out for not being judged in one of them."""

    def judged(of: Whole) -> set[int]:
        return {place for place, task in of.standing.items() if task.status == "judged"}

    shared = judged(first) & judged(second)
    counted = []
    for a in range(len(first.evaluation.solvers)):
        for b in range(len(second.evaluation.solvers)):
            tally = {(True, True): 0, (True, False): 0, (False, True): 0, (False, False): 0}
            for place in shared:
                mine, theirs = first.attempts.get(place, {}).get(a), second.attempts.get(place, {}).get(b)
                tally[(bool(mine and mine.solved), bool(theirs and theirs.solved))] += 1
            counted.append(
                Pair(a, b, tally[(True, True)], tally[(True, False)], tally[(False, True)], tally[(False, False)])
            )
    return counted, len(first.items) - len(shared)


def export(found: Whole, set_name: str, connection: Connection, figures: list[evaluations.Figures]) -> dict[str, Any]:
    """An evaluation's results as `evaluation.json`.

    It holds the SQL each solver's model wrote, which may name values from the
    database. It holds no reference SQL and no result rows, so it can be given
    to someone who must not see the solutions.
    """
    evaluation, version = found.evaluation, found.version
    tasks = []
    for item in found.items:
        standing = found.standing.get(item.place)
        tasks.append(
            {
                "place": item.place,
                "task": str(item.task_id),
                "title": item.title,
                "revision": item.revision_number,
                "standing": standing.status if standing else "pending",
                "not_judged_because": standing.reason if standing else "",
                "attempts": [
                    {
                        "solver": number,
                        "solved": attempt.solved,
                        "outcome": attempt.outcome,
                        "sql": attempt.sql,
                        "tables_shown": list(attempt.shown),
                        "reference_tables_shown": attempt.covered,
                        "provider": attempt.provider,
                        "model": attempt.model,
                    }
                    for number, attempt in sorted(found.attempts.get(item.place, {}).items())
                ],
            }
        )
    judged = sum(1 for t in found.standing.values() if t.status == "judged")
    return {
        "evaluation": str(evaluation.id),
        "status": evaluation.status,
        "task_set": set_name,
        "version": version.number,
        "fingerprint": version.fingerprint,
        "connection": connection.name,
        "graph_build": str(evaluation.build_id),
        "requested_at": evaluation.requested_at.isoformat(),
        "finished_at": evaluation.finished_at.isoformat() if evaluation.finished_at else None,
        "what_a_figure_is": "tasks solved, of the tasks judged, one attempt for each task and solver",
        "tasks": {
            "in_version": len(found.items),
            "judged": judged,
            "not_judged": sum(1 for t in found.standing.values() if t.status == "not_judged"),
        },
        "solvers": [
            {"solver": number, **named, "solved": figures[number].solved, "attempted": figures[number].attempted}
            for number, named in enumerate(evaluation.solvers)
        ],
        "results": tasks,
    }


def downloaded(db: Db, connection: Connection, found: Whole, *, actor: User, at: datetime) -> None:
    """The audit entry for a download of an evaluation's results. Does not commit."""
    audit.record(
        db,
        at=at,
        actor=actor,
        action="evaluation.downloaded",
        workspace_id=connection.workspace_id,
        target=found.version.set_name,
        details=_details(connection, found.evaluation) | {"version": found.version.number},
    )


def of_workspace(db: Db, workspace_id: uuid.UUID, evaluation_id: uuid.UUID) -> tuple[Evaluation, Connection] | None:
    """An evaluation and its connection, when the connection is the workspace's."""
    evaluation = db.get(Evaluation, evaluation_id)
    connection = db.get(Connection, evaluation.connection_id) if evaluation is not None else None
    if evaluation is None or connection is None or connection.workspace_id != workspace_id:
        return None
    return evaluation, connection
