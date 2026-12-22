"""A run: propose tasks from the graph, have each written, and keep those that pass.

    proposals --> author --> checks --> accepted
                    ^           |
                    +-- repair -+   (a limited number of times, then rejected)

A run is two steps, so that whoever drives it can store it as it goes, stop it
and carry it on (docs/platform/P5.md): `propose`, which selects the proposals,
and `work_task`, which takes one proposal to a decided task. `run` is the two
in a loop, and is what the command line calls. A proposal is plain data and
can be stored and read back, so a run that carries on works the proposals it
already has and asks the designer nothing.

The models propose and write; whether a task is kept is decided only by the
checks, which run queries and compare what they return. A task that is not
accepted is kept in the result with every attempt and the reason, so a run can
say what it rejected and why.

The last check is solver agreement: a model given only the question must reach
the reference result. A task that fails it is not sent back for repair, because
rewording a question until the solvers agree would fit the task to the solvers.
It is rejected as ambiguous or unsolved, and kept in the result with the reason.

Two advisory checks are then made on each accepted task. They are reported and
never decide anything (VAL-15).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from graph_task_factory.engine import advisory
from graph_task_factory.engine.checks import CheckResult, Context, Draft, Limits, Scope, solvers_agree
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import LLMError, RunStopped
from graph_task_factory.engine.graph.store import GraphStore
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import QueryResult
from graph_task_factory.engine.solvers import SolverKind, schema_text, tables_to_show
from graph_task_factory.engine.stages import author as author_stage
from graph_task_factory.engine.stages.outline import OutlineOptions
from graph_task_factory.engine.stages.propose import Proposal, ProposeResult, propose
from graph_task_factory.engine.stages.trial import Trying
from graph_task_factory.engine.stages.validate import passed, scope_from_store, validate

# After this many author calls in a row fail, the model is taken to be unusable and the run stops.
STOP_AFTER_FAILURES = 3


@dataclass(frozen=True)
class RunOptions:
    outlines: OutlineOptions = field(default_factory=OutlineOptions)
    # Times a refused draft goes back to the author before the task is rejected.
    repairs: int = 2
    limits: Limits = field(default_factory=Limits)
    trust_joins_from: float = 0.8
    # What the solver is shown beside the question (see solvers/schema.py).
    solver_kind: SolverKind = SolverKind.SCHEMA_WITH_VALUES
    # Keep the names of columns marked as personal data from every model, as well as their values.
    # No outline then joins on one: the author could not write a join it cannot name.
    hide_personal_names: bool = False

    @property
    def drawing(self) -> OutlineOptions:
        """The outline options with this run's own choices carried into them."""
        return replace(self.outlines, hide_personal_names=self.hide_personal_names)


@dataclass
class Attempt:
    # None when the author gave no usable answer; `error` then says why.
    draft: Draft | None
    checks: list[CheckResult] = field(default_factory=list)
    error: str = ""


@dataclass
class TaskOutcome:
    proposal: Proposal
    attempts: list[Attempt] = field(default_factory=list)
    accepted: bool = False
    # The accepted draft's result: the task's expected result.
    result: QueryResult | None = None
    # Advisory checks on an accepted task. Reported; they decide nothing.
    advisory: list[CheckResult] = field(default_factory=list)

    @property
    def draft(self) -> Draft | None:
        """The accepted draft, or the last one written."""
        for attempt in reversed(self.attempts):
            if attempt.draft is not None:
                return attempt.draft
        return None

    @property
    def written(self) -> bool:
        """Whether the author gave a usable answer at the last attempt. False for a task with no attempt."""
        return bool(self.attempts) and self.attempts[-1].draft is not None

    @property
    def failed_check(self) -> str:
        """The check the last attempt failed, or "" when the task was accepted."""
        if self.accepted or not self.attempts:
            return ""
        last = self.attempts[-1]
        if last.draft is None:
            return "the author gave no usable answer"
        return last.checks[-1].name if last.checks else ""

    @property
    def status(self) -> str:
        """accepted, ambiguous, unsolved, rejected by the checks, or not written.

        Ambiguous and unsolved are kept apart from the rest: the SQL passed
        every other check, and it is the question that could not be vouched for.
        Not written is a task the author gave no usable answer for: no check
        refused it, because there was nothing to check.
        """
        if self.accepted:
            return "accepted"
        if not self.written:
            return "not written"
        last = self.attempts[-1] if self.attempts else None
        if last is not None and last.checks and last.checks[-1].name == solvers_agree.NAME:
            return str(last.checks[-1].data.get("outcome", "unsolved"))
        return "rejected by the checks"


@dataclass
class RunResult:
    proposed: ProposeResult
    tasks: list[TaskOutcome] = field(default_factory=list)
    author_provider: str = ""
    author_model: str = ""
    solver_provider: str = ""
    solver_model: str = ""
    solver_kind: str = ""
    seconds: float = 0.0
    queries: int = 0
    # Set when the run stopped early because a model kept failing.
    stopped: str = ""

    @property
    def accepted(self) -> list[TaskOutcome]:
        return [t for t in self.tasks if t.accepted]

    @property
    def rejected(self) -> list[TaskOutcome]:
        return [t for t in self.tasks if not t.accepted]

    def with_status(self, status: str) -> list[TaskOutcome]:
        return [t for t in self.tasks if t.status == status]


def work_task(
    proposal: Proposal,
    store: GraphStore,
    connector: Connector,
    author: LLMClient,
    solver: LLMClient,
    describer: LLMClient | None = None,
    options: RunOptions | None = None,
    scope: Scope | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> TaskOutcome:
    """Take one proposal to a decided task: have it written, check it, and repair it within the limit.

    `scope` is what tasks may use, read from the graph; pass it when working
    many tasks so that it is read once. `should_stop` is asked before each
    attempt; when it says yes, `RunStopped` is raised and the task is left
    undecided, with nothing of it kept.
    """
    options = options or RunOptions()
    scope = scope or scope_from_store(store, options.trust_joins_from)
    outcome = TaskOutcome(proposal=proposal)
    context_text = author_stage.table_context(store, proposal.outline, options.hide_personal_names)
    shown = tables_to_show(store, proposal.outline)
    solver_schema = schema_text(store, shown, options.solver_kind, options.hide_personal_names)
    earlier: list[tuple[Draft, CheckResult]] = []
    for _ in range(options.repairs + 1):
        if should_stop is not None and should_stop():
            raise RunStopped("The run was stopped")
        try:
            draft = author_stage.write(author, proposal, context_text, scope.database_type, earlier)
        except LLMError as e:
            outcome.attempts.append(Attempt(draft=None, error=str(e)))
            break
        context = Context(
            connector=connector,
            scope=scope,
            limits=options.limits,
            outline=proposal.outline,
            solver=solver,
            solver_schema=solver_schema,
            solver_shown={"kind": options.solver_kind.value, "tables": shown},
        )
        checks = validate(draft, context)
        outcome.attempts.append(Attempt(draft=draft, checks=checks))
        if passed(checks):
            outcome.accepted, outcome.result = True, context.result
            outcome.advisory = advisory.run_all(draft, context, describer)
            break
        if checks[-1].name == solvers_agree.NAME:
            # Not repaired: rewording until the solvers agree would fit the task to them.
            break
        earlier.append((draft, checks[-1]))
    return outcome


class AuthorFailures:
    """Counts tasks in a row that the author gave no usable answer for, and says when a run should stop.

    One such task is a bad answer. Several in a row is a model that cannot be
    used: carrying on would spend the whole run finding that out again.
    """

    def __init__(self, limit: int = STOP_AFTER_FAILURES) -> None:
        self.limit, self.in_a_row = limit, 0

    def after(self, outcome: TaskOutcome) -> str:
        """Count a decided task. Returns why the run should stop, or "" to carry on."""
        if outcome.written:
            self.in_a_row = 0
            return ""
        self.in_a_row += 1
        if self.in_a_row < self.limit:
            return ""
        error = outcome.attempts[-1].error if outcome.attempts else ""
        return f"the author failed {self.limit} times in a row: {error}"


def run(
    store: GraphStore,
    connector: Connector,
    designer: LLMClient,
    author: LLMClient,
    solver: LLMClient,
    describer: LLMClient | None = None,
    options: RunOptions | None = None,
) -> RunResult:
    """Generate tasks from `store`, validating each against the database behind `connector`.

    `describer` is used only for an advisory check; without it that check is not made.
    """
    options = options or RunOptions()
    started, queries_before = time.monotonic(), connector.queries_sent
    scope = scope_from_store(store, options.trust_joins_from)
    proposed = propose(store, designer, options.drawing, trying=Trying(connector, scope, options.limits))
    result = RunResult(
        proposed=proposed,
        author_provider=author.provider,
        author_model=author.model,
        solver_provider=solver.provider,
        solver_model=solver.model,
        solver_kind=options.solver_kind.value,
    )
    if proposed.stopped:
        result.stopped = proposed.stopped

    failures = AuthorFailures()
    for proposal in proposed.proposals:
        if result.stopped:
            break
        outcome = work_task(proposal, store, connector, author, solver, describer, options, scope)
        result.tasks.append(outcome)
        result.stopped = failures.after(outcome)
    result.seconds = time.monotonic() - started
    result.queries = connector.queries_sent - queries_before
    return result
