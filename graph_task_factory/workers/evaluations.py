"""The job that carries out an evaluation, and carries one on (docs/product/R2.md).

Given an evaluation's id, it claims it and then:

1. reads every package of the version and checks it against the hash the
   version recorded. One that is missing or altered fails the evaluation
   whole, before any model is asked: an evaluation of part of a version is not
   an evaluation of that version;
2. for each task, runs its reference SQL again. A task whose reference no
   longer returns its recorded result is not judged, and no solver is asked
   about it;
3. for each judged task, has each solver make its one attempt.

Each task's standing and each attempt is written when it is decided, so an
evaluation taken up again has only to look at what is stored: it asks nothing
it already has an answer to.

A solver is given a question and what the graph shows for it. Nothing of a
package but its question reaches a model: the reference SQL is run by this job
and the expected result is compared by it. A solver's rows are compared and
dropped; they are never stored or logged.

The models come from this service's environment, as for a run.
"""

from __future__ import annotations

import logging
import threading
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import evaluations, task_sets, workspace_settings
from graph_task_factory.dal.models import Connection, Evaluation, TaskRevision
from graph_task_factory.engine import evaluate
from graph_task_factory.engine.config import ModelSettings, Provider, RoleModel
from graph_task_factory.engine.connectors import Connector, connect
from graph_task_factory.engine.errors import ConnectorError, GraphError, LLMError
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.llm.roles import client_for
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, QueryResult
from graph_task_factory.engine.pipeline import STOP_AFTER_FAILURES
from graph_task_factory.engine.solvers import SolverKind
from graph_task_factory.utils import task_package
from graph_task_factory.utils.addresses import Resolver
from graph_task_factory.workers import stores
from graph_task_factory.workers.connecting import CannotConnect, connection_settings
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.spending import Spending

log = logging.getLogger(__name__)

# Seconds between two marks that an evaluation is still at work: as for a run.
BEAT_SECONDS = 15.0


# How an evaluation that stopped at the workspace's limit ends, and what its page then says can be done.
STOPPED = "stopped"
CAN_BE_CARRIED_ON = "What was decided is kept, and the evaluation can be carried on from here when the limit allows."


def _now() -> datetime:
    return datetime.now(UTC)


class _Abandoned(Exception):
    """The evaluation is no longer this job's: it was taken up elsewhere, or is gone. Nothing more is written."""


class _Stopped(Exception):
    """The evaluation ends here, as `status` and for the reason given."""

    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status, self.reason = status, reason


@dataclass(frozen=True)
class Solver:
    """One solver of an evaluation: how it is shown the database, and the model that writes its SQL."""

    kind: SolverKind
    client: LLMClient


def solvers_of(settings: ModelSettings, evaluation: Evaluation) -> list[Solver]:
    """The evaluation's solvers, in its order: the models it was started with, reached at this
    installation's addresses.

    Raises `LLMError` when a way of showing is not one or a model cannot be set
    up. No other model is used in its place.
    """
    clients: dict[RoleModel, LLMClient] = {}
    made = []
    for named in evaluation.solvers:
        try:
            kind = SolverKind(named["show"])
            chosen = RoleModel(provider=Provider(named["provider"]), model=named["model"])
        except (ValueError, KeyError, TypeError) as e:
            raise LLMError("A solver this evaluation names cannot be used") from e
        if chosen not in clients:
            clients[chosen] = client_for(chosen, settings)
        made.append(Solver(kind, clients[chosen]))
    return made


@dataclass(frozen=True)
class _Task:
    """One task of the version, as the job needs it. Only `case.question` is ever shown to a model."""

    place: int
    case: evaluate.Case
    reference_sql: str


def _beat(
    session_factory: sessionmaker[Session],
    evaluation: Evaluation,
    stop: threading.Event,
    every: float,
    now: Callable[[], datetime],
) -> None:
    """Mark the evaluation as heard from until told to stop. Runs in a thread of its own."""
    while not stop.wait(every):
        try:
            with session_factory() as db:
                still_ours = evaluations.heard(db, evaluation, now())
                db.commit()
            if still_ours is None:
                return
        except Exception as e:
            # Tried again at the next beat. If none gets through, it is rightly read as interrupted.
            log.warning("evaluation %s: could not mark it as heard from (%s)", evaluation.id, type(e).__name__)


class _Work:
    """One claimed evaluation being carried out."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        evaluation: Evaluation,
        connection: Connection,
        settings: WorkerSettings,
        solvers: list[Solver],
        now: Callable[[], datetime],
    ) -> None:
        self.sessions, self.evaluation, self.connection = session_factory, evaluation, connection
        self.settings, self.solvers, self.now = settings, solvers, now
        # Whether marked columns' names are kept from the models: the workspace's setting as it stands
        # when the evaluation is taken up, as a build uses the settings as they stand.
        with session_factory() as db:
            self.hide_names = workspace_settings.personal_data(db, connection.workspace_id).hide_names
        self.spending = Spending(
            session_factory,
            [solver.client for solver in solvers],
            workspace_id=connection.workspace_id,
            connection_id=connection.id,
            kind="evaluation",
            record_id=evaluation.id,
            currency=settings.currency,
            now=now,
        )

    def check_stop(self) -> None:
        """Asked before each question to the database or a model: was cancelling asked for? Also marks the
        evaluation as heard from."""
        with self.sessions() as db:
            asked = evaluations.heard(db, self.evaluation, self.now())
            db.commit()
        if asked is None:
            raise _Abandoned
        if asked:
            raise _Stopped("cancelled", "Cancelled. What was already decided is kept.")

    def packages(self) -> list[_Task]:
        """Every task of the version, read from its package and checked against the version's record.

        Raises `_Stopped` for the first that is missing, damaged or not as the
        version recorded it.
        """
        with self.sessions() as db:
            items = task_sets.version_items(db, self.evaluation.version_id)
            revisions = {r.id: r for r in task_sets.revisions_of(db, self.evaluation.version_id)}
        found = []
        for item in items:
            revision: TaskRevision | None = revisions.get(item.revision_id)
            folder = stores.package_at(self.settings.data_dir, revision.package) if revision is not None else None
            try:
                if folder is None:
                    raise task_package.PackageError("its record does not say where its package is")
                package = task_package.read(folder)
            except task_package.PackageError:
                # Which task, by its place; what the package's error says may quote the package.
                said = f"This version cannot be evaluated whole: the package of task {item.place} cannot be read."
                raise _Stopped("failed", said) from None
            if task_package.content_hash(package) != item.content_hash:
                raise _Stopped(
                    "failed",
                    f"This version cannot be evaluated whole: the package of task {item.place} "
                    "is not as the version recorded it.",
                )
            expected = QueryResult(columns=package.columns, rows=package.rows)
            case = evaluate.Case(str(item.task_id), package.question, expected, tuple(t.name for t in package.tables))
            found.append(_Task(item.place, case, package.sql))
        if not found:
            raise _Stopped("failed", "This version holds no tasks.")
        return found

    def judge(self, task: _Task, database_type: DatabaseType, connector: Connector) -> bool:
        """Run the task's reference again and write whether it can be judged."""
        self.check_stop()
        standing = evaluate.still_answers(task.reference_sql, task.case.expected, database_type, connector)
        with self.sessions() as db:
            written = evaluations.decide_task(
                db, self.evaluation, task.place, self.now(), standing.judged, standing.reason
            )
            db.commit()
        if not written:
            raise _Abandoned
        return standing.judged

    def attempt(self, task: _Task, number: int, store: GraphStore, connector: Connector) -> bool:
        """Have one solver make its attempt and write it. Returns whether its model answered at all."""
        self.check_stop()
        solver = self.solvers[number]
        made = evaluate.attempt(task.case, solver.kind, store, connector, solver.client, self.hide_names)
        with self.sessions() as db:
            written = evaluations.record_attempt(
                db,
                self.evaluation,
                task.place,
                number,
                self.now(),
                solved=made.solved,
                outcome=made.outcome,
                sql=made.sql,
                shown=list(made.shown),
                covered=made.covered,
                provider=solver.client.provider,
                model=solver.client.model,
            )
            db.commit()
        if not written:
            raise _Abandoned
        return made.answered

    def carry_out(self, open_connector: Callable[[ConnectionSettings], Connector], resolve: Resolver | None) -> None:
        """Take the evaluation to its end. Raises `_Stopped` when it ends early, and `_Abandoned`."""
        path = stores.existing_store(self.settings.data_dir, self.connection.id, self.evaluation.build_id)
        if not path.is_dir():
            raise _Stopped("failed", "The graph this evaluation shows its solvers is no longer kept. Start another.")
        try:
            source_settings = connection_settings(self.connection, self.settings, resolve)
        except CannotConnect as e:
            raise _Stopped("failed", e.detail) from None
        # Checked whenever the evaluation is taken up, not only the first time: a package altered while it
        # was interrupted is found too.
        tasks = self.packages()
        if self.evaluation.stage == "checking":
            with self.sessions() as db:
                stored = evaluations.store_tasks(db, self.evaluation, self.now(), len(tasks))
                db.commit()
            if not stored:
                raise _Abandoned
        with self.sessions() as db:
            standing = {t.place: t.status for t in evaluations.tasks(db, self.evaluation.id)}
            done = {(a.place, a.solver) for a in evaluations.attempts(db, self.evaluation.id)}
        # Attempts in a row that each solver's model gave no answer to. Not kept across a carrying on:
        # a model that still cannot be used is found out again within a few questions.
        silent = [0] * len(self.solvers)
        with GraphStore.open(path) as store, open_connector(source_settings) as connector:
            source = store.source()
            if source["id"] != str(self.connection.id):
                raise _Stopped("failed", "The graph this evaluation reads was not built from this connection.")
            database_type = DatabaseType(source["database_type"])
            for task in tasks:
                state = standing.get(task.place)
                if state is None:
                    raise _Stopped("failed", "The version's tasks are not the ones this evaluation stored.")
                if state == "pending":
                    state = "judged" if self.judge(task, database_type, connector) else "not_judged"
                if state != "judged":
                    continue
                waiting = [n for n in range(len(self.solvers)) if (task.place, n) not in done]
                if not waiting:
                    continue
                # Between tasks, not between attempts: a limit is overshot by at most one task's cost.
                limit = self.spending.stops()
                if limit:
                    said = f"Stopped before its next task. {limit} {CAN_BE_CARRIED_ON}"
                    raise _Stopped(STOPPED, said)
                try:
                    for number in waiting:
                        solver = self.solvers[number]
                        silent[number] = 0 if self.attempt(task, number, store, connector) else silent[number] + 1
                        if silent[number] >= STOP_AFTER_FAILURES:
                            raise _Stopped(
                                "failed",
                                f"The evaluation was stopped: {solver.client.provider} {solver.client.model} gave "
                                f"no answer {STOP_AFTER_FAILURES} times in a row. Those attempts are recorded as "
                                "not solved.",
                            )
                finally:
                    # Whatever became of the task, its solvers were asked.
                    self.spending.count()


def run_evaluation(
    session_factory: sessionmaker[Session],
    evaluation_id: uuid.UUID,
    settings: WorkerSettings,
    solvers: list[Solver] | Callable[[Evaluation], list[Solver]],
    *,
    open_connector: Callable[[ConnectionSettings], Connector] = connect,
    resolve: Resolver | None = None,
    now: Callable[[], datetime] = _now,
    beat_seconds: float | None = BEAT_SECONDS,
) -> bool:
    """Carry out one evaluation, or carry one on. True when how it ended was written; False when it was not
    this job's.

    `open_connector`, `resolve` and `now` are replaced in tests; `beat_seconds=None` runs without the thread.
    """
    with session_factory() as db:
        evaluation = evaluations.claim(db, evaluation_id, now(), settings.run_patience)
        connection = db.get(Connection, evaluation.connection_id) if evaluation is not None else None
        db.commit()
    if evaluation is None or connection is None:
        log.info("evaluation %s: not there to take", evaluation_id)
        return False
    if callable(solvers):
        try:
            solvers = solvers(evaluation)
        except LLMError as e:
            # The engine's own sentence, which names the setting that is missing and never its value.
            with session_factory() as db:
                reason = f"This runner's models could not be set up: {e}."
                written = evaluations.finish(db, evaluation, now(), "failed", reason)
                db.commit()
            return written

    stop = threading.Event()
    beating = None
    if beat_seconds is not None:
        beating = threading.Thread(
            target=_beat,
            args=(session_factory, evaluation, stop, beat_seconds, now),
            name="evaluation-heartbeat",
            daemon=True,
        )
        beating.start()
    status, stopped = "finished", ""
    try:
        if len(solvers) != len(evaluation.solvers):
            raise _Stopped("failed", "This runner's solvers are not the ones the evaluation names.")
        _Work(session_factory, evaluation, connection, settings, solvers, now).carry_out(open_connector, resolve)
    except _Abandoned:
        log.info("evaluation %s: no longer this job's; left as it is", evaluation_id)
        return False
    except _Stopped as e:
        status, stopped = e.status, e.reason
    except stores.NoDataDirectory as e:
        status, stopped = "failed", f"This runner has nowhere to read graphs or tasks: {e}."
    except (ConnectorError, GraphError) as e:
        status, stopped = "failed", str(e)
    except Exception as e:
        # Where it happened is logged; the exception's own text, which may quote a value, is not.
        where = "".join(traceback.format_tb(e.__traceback__))
        log.error("evaluation %s failed unexpectedly: %s\n%s", evaluation_id, type(e).__name__, where)
        status = "failed"
        stopped = "The evaluation failed in a way that was not expected. The details are in the runner's log."
    finally:
        stop.set()
        if beating is not None:
            beating.join(timeout=5)

    with session_factory() as db:
        written = evaluations.finish(db, evaluation, now(), status, stopped)
        db.commit()
    log.info("evaluation %s: %s%s", evaluation_id, status, "" if written else " (no longer this job's)")
    return written
