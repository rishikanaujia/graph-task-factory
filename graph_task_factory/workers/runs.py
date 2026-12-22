"""The job that carries out a run, and carries one on (docs/platform/P5.md).

Given a run's id, it claims the run, opens the graph the run reads and the
connection's database, and takes the engine's two steps: proposing, then one
proposal at a time into a decided task. It stores the run as it goes:

- the proposals, each as a pending task, in the write that moves the run from
  proposing to working;
- each task when it is decided, an accepted one's package on disk first.

So a run that is claimed again, because its runner died, has only to look at
what is stored. If proposals are there the designer is not asked; every decided
task is left alone; the task that was in flight is worked from its start.

What the models were asked is written as the run goes (`workers/spending.py`):
after proposing, and after each task. Before proposing and before each task
the workspace's monthly limit is read; a run that has reached it ends as
"stopped", keeping what it decided, to be carried on when the limit allows.

A thread marks the record as heard from while a model is waited for. Whether
cancelling was asked for is read before each attempt at a task. No transaction
on the platform database is open while a model or the customer's database is
being waited for.

The models come from this service's environment and are handed in as clients.
Their names, never their address or key, are written to the platform database
when the runner starts, so that the API can say which models a run will use.
"""

from __future__ import annotations

import logging
import threading
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import runs, tasks
from graph_task_factory.dal.models import Connection, Run, RunTask
from graph_task_factory.engine import pipeline
from graph_task_factory.engine.checks import solvers_agree
from graph_task_factory.engine.config import ModelSettings, Provider
from graph_task_factory.engine.connectors import Connector, connect
from graph_task_factory.engine.errors import ConnectorError, GraphError, LLMError, RunStopped
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm.base import LLMClient, Role
from graph_task_factory.engine.llm.offered import Offered, offered
from graph_task_factory.engine.llm.roles import clients_for_roles
from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.engine.stages import package as package_stage
from graph_task_factory.engine.stages.outline import OutlineOptions, Shape
from graph_task_factory.engine.stages.propose import Proposal, ProposeResult, propose
from graph_task_factory.engine.stages.trial import Trying
from graph_task_factory.engine.stages.validate import scope_from_store
from graph_task_factory.utils import task_package
from graph_task_factory.utils.addresses import Resolver
from graph_task_factory.workers import stores
from graph_task_factory.workers.connecting import CannotConnect, connection_settings
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.spending import Spending

log = logging.getLogger(__name__)

# Seconds between two marks that a run is still at work: as for a build.
BEAT_SECONDS = 15.0
# How a run that stopped at the workspace's limit ends, and what its page then says can be done.
STOPPED = "stopped"
CAN_BE_CARRIED_ON = "What was decided is kept, and the run can be carried on from here when the limit allows."
CAN_BE_STARTED_AGAIN = "No model was asked. The run can be carried on when the limit allows."


def _now() -> datetime:
    return datetime.now(UTC)


class _Abandoned(Exception):
    """The run is no longer this job's: it was taken up again elsewhere, or is gone. Nothing more is written."""


@dataclass(frozen=True)
class RunClients:
    """The model each role of a run is done by."""

    designer: LLMClient
    author: LLMClient
    solver: LLMClient
    describer: LLMClient | None = None

    @classmethod
    def from_settings(cls, settings: ModelSettings) -> RunClients:
        made = clients_for_roles(settings)
        return cls(made[Role.DESIGNER], made[Role.AUTHOR], made[Role.SOLVER], made[Role.DESCRIBER])

    def as_data(self) -> dict[str, dict[str, str]]:
        """Each role's provider and model, as a run records them (MOD-8)."""
        named = {"designer": self.designer, "author": self.author, "solver": self.solver, "describer": self.describer}
        return {role: {"provider": c.provider, "model": c.model} for role, c in named.items() if c is not None}


def report_models(session_factory: sessionmaker[Session], settings: ModelSettings, now: datetime | None = None) -> None:
    """Write which provider and model each role is set to use. Names only: no address, no key."""
    roles = {}
    for role in Role:
        chosen = settings.for_role(role)
        # A local model's prompts stay on this installation's machine; the gateway's leave it.
        roles[role.value] = {
            "provider": chosen.provider.value,
            "model": chosen.model,
            "local": chosen.provider is Provider.OLLAMA,
        }
    with session_factory() as db:
        runs.report_models(db, roles, now or _now())
        db.commit()


def report_offers(
    session_factory: sessionmaker[Session],
    settings: ModelSettings,
    now: datetime | None = None,
    list_offered: Callable[[ModelSettings], list[Offered]] = offered,
) -> None:
    """Ask each provider what it offers and write the names, or why they are not known. `list_offered` is
    replaced in tests."""
    found = [
        {
            "provider": o.provider.value,
            "local": o.provider is Provider.OLLAMA,
            "models": list(o.models),
            "problem": o.problem,
        }
        for o in list_offered(settings)
    ]
    with session_factory() as db:
        runs.report_offers(db, found, now or _now())
        db.commit()


def clients_of(settings: ModelSettings, run: Run) -> RunClients:
    """The clients for a run: the models the run was started with, reached at this installation's addresses.

    A run started before runs named their models has none, and uses this
    runner's own. Raises `LLMError` when a model cannot be set up; no other is
    used in its place.
    """
    named = run.asked.get("models") or {}
    return RunClients.from_settings(settings.with_roles(named) if named else settings)


def options_for(run: Run) -> pipeline.RunOptions:
    """What a run was asked for, as the engine takes it. The same for a run that carries on, seed included."""
    asked = run.asked
    outlines = OutlineOptions(
        count=int(asked["count"]),
        shapes=tuple(Shape(s) for s in asked["shapes"]),
        max_joins=int(asked["max_joins"]),
        # The start form does not ask it yet, and a run from before there were several filters did not record it:
        # either draws with the engine's default (docs/product/R17.md).
        max_filters=int(asked.get("max_filters", OutlineOptions.max_filters)),
        seed=run.seed,
    )
    return pipeline.RunOptions(
        outlines=outlines,
        repairs=int(asked["repairs"]),
        hide_personal_names=bool(asked.get("hide_personal_names", False)),
    )


def found_by_proposing(proposed: ProposeResult) -> dict[str, Any]:
    """What proposing found, as a run keeps it: counts, and each outline left out with why."""
    return {
        "outlines_drawn": len(proposed.drawn.outlines),
        "duplicates": proposed.drawn.duplicates,
        "dead_ends": dict(proposed.drawn.dead_ends),
        "proposed": len(proposed.proposals),
        "refused": [{"outline": o.describe(), "reason": why} for o, why in proposed.refused],
        "not_answered": [{"outline": o.describe(), "reason": why} for o, why in proposed.failed],
        # Outlines whose own query, tried against the database, returned nothing or held a condition that changed
        # nothing (docs/product/R17.md). Each check's sentence, never its data.
        "tried": proposed.tried,
        "dropped_when_tried": [{"outline": o.describe(), "reason": why} for o, why in proposed.dropped],
        "stopped": proposed.stopped,
    }


def attempts_as_data(outcome: pipeline.TaskOutcome) -> list[dict[str, Any]]:
    """Every attempt as a run's page shows it: the question, the SQL, and each check's sentence.

    A check's own data is left out, since it can hold rows from the customer's
    database, but for what each solver run wrote and how it ended, which holds none.
    """
    attempts = []
    for attempt in outcome.attempts:
        solver_runs: list[Any] = []
        for check in attempt.checks:
            if check.name == solvers_agree.NAME:
                keep = ("run", "provider", "model", "sql", "outcome")
                solver_runs = [{k: r[k] for k in keep if k in r} for r in check.data.get("runs", [])]
        attempts.append(
            {
                "question": attempt.draft.question if attempt.draft else None,
                "sql": attempt.draft.sql if attempt.draft else None,
                "error": attempt.error,
                "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in attempt.checks],
                "solver_runs": solver_runs,
            }
        )
    return attempts


def decided_as_data(outcome: pipeline.TaskOutcome) -> dict[str, Any]:
    """How a task ended, as the columns of its row."""
    last = outcome.attempts[-1] if outcome.attempts else None
    failed = next((c for c in last.checks if not c.passed), None) if last else None
    reason = failed.detail if failed else (last.error if last and last.draft is None else "")
    return {
        "question": outcome.draft.question if outcome.draft else "",
        "failed_check": outcome.failed_check,
        "reason": reason,
        "attempts": attempts_as_data(outcome),
        "advisory": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in outcome.advisory],
    }


def _beat(
    session_factory: sessionmaker[Session], run: Run, stop: threading.Event, every: float, now: Callable[[], datetime]
) -> None:
    """Mark the run as heard from until told to stop. Runs in a thread of its own, with sessions of its own."""
    while not stop.wait(every):
        try:
            with session_factory() as db:
                still_ours = runs.heard(db, run, now())
                db.commit()
            if still_ours is None:
                return
        except Exception as e:
            # Tried again at the next beat. If none gets through, the run is rightly read as interrupted.
            log.warning("run %s: could not mark it as heard from (%s)", run.id, type(e).__name__)


class _Work:
    """One claimed run being carried out: the engine's steps, and what is written between them."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        run: Run,
        connection: Connection,
        settings: WorkerSettings,
        clients: RunClients,
        now: Callable[[], datetime],
    ) -> None:
        self.sessions, self.run, self.connection = session_factory, run, connection
        self.settings, self.clients, self.now = settings, clients, now
        self.options = options_for(run)
        asked = (clients.designer, clients.author, clients.solver, clients.describer)
        self.spending = Spending(
            session_factory,
            asked,
            workspace_id=connection.workspace_id,
            connection_id=connection.id,
            kind="run",
            record_id=run.id,
            currency=settings.currency,
            now=now,
        )

    def should_stop(self) -> bool:
        """Asked before each attempt at a task: was cancelling asked for? Also marks the run as heard from."""
        with self.sessions() as db:
            asked = runs.heard(db, self.run, self.now())
            db.commit()
        if asked is None:
            raise _Abandoned
        return asked

    def propose(self, store: GraphStore, connector: Connector) -> ProposeResult:
        """Have the proposals selected, each outline tried against the database first, and keep them. Raises
        `_Abandoned` when they could not be kept."""
        trying = Trying(connector, scope_from_store(store, self.options.trust_joins_from), self.options.limits)
        try:
            proposed = propose(store, self.clients.designer, self.options.drawing, trying=trying)
        finally:
            # Whatever became of it, the designer was asked.
            self.spending.count()
        kept = [
            {
                "proposal": p.model_dump(mode="json"),
                "title": p.title,
                "shape": p.outline.shape.value,
                "difficulty": p.outline.facets.difficulty,
            }
            for p in proposed.proposals
        ]
        with self.sessions() as db:
            stored = runs.store_proposals(db, self.run, self.now(), kept, found_by_proposing(proposed))
            db.commit()
        if not stored:
            raise _Abandoned
        return proposed

    def decide(self, store: GraphStore, task: RunTask, outcome: pipeline.TaskOutcome, source: dict[str, Any]) -> None:
        """Write how a task ended; an accepted one's package goes to disk first."""
        found = decided_as_data(outcome)
        if outcome.accepted:
            folder = stores.package_path(self.settings.data_dir, self.connection.id, self.run.id, task.id)
            models = self.clients.as_data()
            said = package_stage.RunModels(
                designer="{provider} {model}".format(**models["designer"]),
                author="{provider} {model}".format(**models["author"]),
                solver="{provider} {model}".format(**models["solver"]),
                solver_shown=self.options.solver_kind.value,
            )
            wanted = self.options.outlines.count
            info = package_stage.RunInfo(run_id=str(self.run.id), source=source, seed=self.run.seed, wanted=wanted)
            package = package_stage.build_package(task.place, outcome, said, info, store)
            task_package.write(folder, package)
            found["package"] = stores.package_location(self.connection.id, self.run.id, task.id)
            with self.sessions() as db:
                # The run's row and the task it becomes, in one write: never one without the other.
                written = tasks.record_accepted(
                    db,
                    self.run,
                    task.id,
                    self.now(),
                    found,
                    tables=[t.name for t in package.tables],
                    result_hash=task_package.result_hash(package.columns, package.rows),
                    snapshot=package.snapshot,
                )
                db.commit()
            if not written:
                raise _Abandoned
            return
        with self.sessions() as db:
            written = runs.decide_task(db, self.run, task.id, self.now(), outcome.status, **found)
            db.commit()
        if not written:
            raise _Abandoned

    def carry_out(
        self, open_connector: Callable[[ConnectionSettings], Connector], resolve: Resolver | None
    ) -> tuple[str, str]:
        """Take the run as far as it goes. Returns the status to record and why it stopped early, if it did."""
        path = stores.existing_store(self.settings.data_dir, self.connection.id, self.run.build_id)
        if not path.is_dir():
            return "failed", "The graph this run reads is no longer kept. Start a new run."
        try:
            source_settings = connection_settings(self.connection, self.settings, resolve)
        except CannotConnect as e:
            return "failed", e.detail
        try:
            with GraphStore.open(path) as store, open_connector(source_settings) as connector:
                source = store.source()
                if source["id"] != str(self.connection.id):
                    # Tasks would be checked against a database the graph was not built from.
                    return "failed", "The graph this run reads was not built from this connection."
                if self.run.stage == "proposing":
                    limit = self.spending.stops()
                    if limit:
                        return STOPPED, f"Stopped before any task was proposed. {limit} {CAN_BE_STARTED_AGAIN}"
                    proposed = self.propose(store, connector)
                    if not proposed.proposals:
                        if proposed.stopped:
                            return "failed", f"No task was proposed: {proposed.stopped}."
                        return "finished", "No task could be proposed from this graph with these choices."
                with self.sessions() as db:
                    waiting = runs.pending_tasks(db, self.run.id)
                scope = scope_from_store(store, self.options.trust_joins_from)
                failures = pipeline.AuthorFailures()
                for task in waiting:
                    # Between tasks, not between requests: a limit is overshot by at most one task's cost.
                    limit = self.spending.stops()
                    if limit:
                        return STOPPED, f"Stopped before its next task. {limit} {CAN_BE_CARRIED_ON}"
                    try:
                        outcome = pipeline.work_task(
                            Proposal.model_validate(task.proposal),
                            store,
                            connector,
                            self.clients.author,
                            self.clients.solver,
                            self.clients.describer,
                            self.options,
                            scope,
                            self.should_stop,
                        )
                    except RunStopped:
                        return "cancelled", "Cancelled. The tasks already decided are kept."
                    finally:
                        # Counted before the task is decided, and when it is not: what was asked was asked.
                        self.spending.count()
                    self.decide(store, task, outcome, source)
                    why = failures.after(outcome)
                    if why:
                        return "failed", f"The run was stopped: {why}."
        except ConnectorError as e:
            return "failed", str(e)
        except GraphError as e:
            return "failed", str(e)
        return "finished", ""


def run_run(
    session_factory: sessionmaker[Session],
    run_id: uuid.UUID,
    settings: WorkerSettings,
    clients: RunClients | Callable[[Run], RunClients],
    *,
    open_connector: Callable[[ConnectionSettings], Connector] = connect,
    resolve: Resolver | None = None,
    now: Callable[[], datetime] = _now,
    beat_seconds: float | None = BEAT_SECONDS,
) -> bool:
    """Carry out one run, or carry one on. True when how it ended was written; False when it was not this job's.

    `open_connector`, `resolve` and `now` are replaced in tests; `beat_seconds=None` runs without the thread.
    """
    with session_factory() as db:
        run = runs.claim(db, run_id, now(), settings.run_patience)
        connection = db.get(Connection, run.connection_id) if run is not None else None
        db.commit()
    if run is None or connection is None:
        log.info("run %s: not there to take", run_id)
        return False
    if callable(clients):
        # The run says which models it was started with; this runner supplies where they are.
        try:
            clients = clients(run)
        except LLMError as e:
            # The engine's own sentence, which names the setting that is missing and never its value.
            with session_factory() as db:
                written = runs.finish(db, run, now(), "failed", f"This runner's models could not be set up: {e}.")
                db.commit()
            return written
    with session_factory() as db:
        runs.heard(db, run, now(), models=clients.as_data())
        db.commit()

    stop = threading.Event()
    beating = None
    if beat_seconds is not None:
        beating = threading.Thread(
            target=_beat, args=(session_factory, run, stop, beat_seconds, now), name="run-heartbeat", daemon=True
        )
        beating.start()
    try:
        status, stopped = _Work(session_factory, run, connection, settings, clients, now).carry_out(
            open_connector, resolve
        )
    except _Abandoned:
        log.info("run %s: no longer this job's; left as it is", run_id)
        return False
    except stores.NoDataDirectory as e:
        status, stopped = "failed", f"This runner has nowhere to read graphs or keep tasks: {e}."
    except Exception as e:
        # Where it happened is logged; the exception's own text, which may quote a value, is not.
        where = "".join(traceback.format_tb(e.__traceback__))
        log.error("run %s failed unexpectedly: %s\n%s", run_id, type(e).__name__, where)
        status = "failed"
        stopped = "The run failed in a way that was not expected. The details are in the runner's log."
    finally:
        stop.set()
        if beating is not None:
            beating.join(timeout=5)

    with session_factory() as db:
        written = runs.finish(db, run, now(), status, stopped)
        db.commit()
    log.info("run %s: %s%s", run_id, status, "" if written else " (no longer this job's)")
    return written
