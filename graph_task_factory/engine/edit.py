"""A person's edit of a task: checked as a generated task is, and packaged if it passes (docs/product/R3.md).

An edit is a title, a question and SQL that a person wrote, starting from a
task the checks accepted. It is not the task until the same nine hard checks
have passed on it, in their order, ending with solver agreement. None is
skipped, and nothing is repaired: the person reads which check refused it and
decides what to write next.

**The outline stands only while the SQL still is it.** A task's shape, joins
and difficulty were read from the outline it was drawn from. `still_the_outline`
asks the outline check itself; when the edited SQL no longer reads the
outline's tables with its filters, the edit is checked with no outline, the
revision records none, and its shape and difficulty are "not measured": nobody
measured the task the person wrote.

Two steps, as a run and an evaluation are: `check` decides an edit, and
`package` makes what was decided into a package. Nothing here stores anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from graph_task_factory.engine import advisory, sql
from graph_task_factory.engine.checks import CheckResult, Context, Draft, Limits, Scope, solvers_agree
from graph_task_factory.engine.checks import sql_follows_the_outline as follows
from graph_task_factory.engine.compare import normalise
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import SqlError
from graph_task_factory.engine.graph.store import GraphStore
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import QueryResult
from graph_task_factory.engine.solvers import SolverKind, schema_text, tables_among_distractors, tables_to_show
from graph_task_factory.engine.stages.outline import Outline
from graph_task_factory.engine.stages.validate import passed, scope_from_store, validate
from graph_task_factory.utils.task_package import NOT_MEASURED, Check, TableState, TaskPackage


@dataclass(frozen=True)
class Edit:
    """What a person asked a task to become."""

    title: str
    question: str
    sql: str

    @property
    def draft(self) -> Draft:
        return Draft(question=self.question, sql=self.sql)


@dataclass(frozen=True)
class EditOptions:
    limits: Limits = field(default_factory=Limits)
    trust_joins_from: float = 0.8
    # What the solver is shown beside the question (see solvers/schema.py).
    solver_kind: SolverKind = SolverKind.SCHEMA_WITH_VALUES
    hide_personal_names: bool = False


@dataclass
class EditOutcome:
    edit: Edit
    # The outline the task is still of, or None: it had none, or the SQL no longer is it.
    outline: Outline | None
    # Whether the task had an outline that the edited SQL left.
    left_outline: bool
    checks: list[CheckResult] = field(default_factory=list)
    accepted: bool = False
    # The edited SQL's result: the revision's expected result.
    result: QueryResult | None = None
    # Advisory checks on an accepted edit. Reported; they decide nothing.
    advisory: list[CheckResult] = field(default_factory=list)
    # The tables the edited SQL reads, in the graph's spelling. Empty when it could not be read.
    tables: list[str] = field(default_factory=list)

    @property
    def failed_check(self) -> str:
        """The check that refused the edit, or "" when it was accepted."""
        return "" if self.accepted or not self.checks else self.checks[-1].name

    @property
    def reason(self) -> str:
        """The refusing check's sentence, or "" when the edit was accepted."""
        return "" if self.accepted or not self.checks else self.checks[-1].detail

    @property
    def status(self) -> str:
        """accepted, ambiguous, unsolved, or rejected by the checks: a run's words for the same things."""
        if self.accepted:
            return "accepted"
        if self.checks and self.checks[-1].name == solvers_agree.NAME:
            return str(self.checks[-1].data.get("outcome", "unsolved"))
        return "rejected by the checks"


def still_the_outline(draft: Draft, outline: Outline | None, connector: Connector, scope: Scope) -> bool:
    """Whether the SQL is still the task the outline describes. The outline check decides, and nothing else."""
    if outline is None:
        return False
    return follows.check(draft, Context(connector=connector, scope=scope, outline=outline)).passed


def _read(draft: Draft, scope: Scope) -> tuple[list[str], list[str]]:
    """The tables the SQL reads, in the graph's spelling, and the texts it compares columns with.

    Empty when the SQL cannot be read: the first check then refuses it, and no solver is asked anything.
    """
    try:
        tree = sql.parse(draft.sql, scope.database_type)
        known = {t.lower(): t for t in scope.tables}
        tables = sorted({known.get(t.lower(), t) for t in sql.tables_used(tree)})
        values = sorted({value for _table, _column, value in sql.equalities(sql.Reading(tree, scope.tables))})
    except SqlError:
        return [], []
    return tables, values


def check(
    edit: Edit,
    outline: Outline | None,
    store: GraphStore,
    connector: Connector,
    solver: LLMClient,
    describer: LLMClient | None = None,
    options: EditOptions | None = None,
    scope: Scope | None = None,
) -> EditOutcome:
    """Decide one edit: every hard check, in order, stopping at the first that refuses.

    `outline` is the one the revision being edited was drawn from, or None when
    it has none. The solver is given the question and the tables to choose
    among, as for a generated task, and nothing else of the edit.
    """
    options = options or EditOptions()
    scope = scope or scope_from_store(store, options.trust_joins_from)
    draft = edit.draft
    kept = outline if still_the_outline(draft, outline, connector, scope) else None
    tables, values = _read(draft, scope)
    # A table the graph does not hold is not shown; the scope check refuses the SQL before any solver is asked.
    readable = [t for t in tables if t in scope.tables]
    shown = tables_to_show(store, kept) if kept else tables_among_distractors(store, readable, values)
    context = Context(
        connector=connector,
        scope=scope,
        limits=options.limits,
        outline=kept,
        solver=solver,
        solver_schema=schema_text(store, shown, options.solver_kind, options.hide_personal_names),
        solver_shown={"kind": options.solver_kind.value, "tables": shown},
    )
    outcome = EditOutcome(edit=edit, outline=kept, left_outline=outline is not None and kept is None, tables=tables)
    outcome.checks = validate(draft, context)
    if passed(outcome.checks):
        outcome.accepted, outcome.result = True, context.result
        outcome.advisory = advisory.run_all(draft, context, describer)
    return outcome


@dataclass(frozen=True)
class EditInfo:
    """What an edited task's package says about where it came from."""

    # The package's own id, and the id of the package the edit started from.
    package_id: str
    edited_from: str
    source: dict[str, Any]
    # "provider model" of the solver, and what it was shown beside the question.
    solver: str
    solver_shown: str
    # Edits of this task the checks refused since its last revision, and how many of those solver agreement refused.
    refused_before: int = 0
    refused_by_solvers: int = 0
    # "edited": a person changed it. "revalidated": the same task, checked again on the data as it is now.
    origin: str = "edited"


def package(outcome: EditOutcome, info: EditInfo, store: GraphStore) -> TaskPackage:
    """An accepted edit as a package. The expected result is what its SQL returned when it was checked."""
    if not outcome.accepted or outcome.result is None:
        raise ValueError("Only an accepted edit can be packaged")
    edit, outline = outcome.edit, outcome.outline
    snapshot = {t["name"]: t for t in store.snapshot_tables()}
    names = list(outline.tables) if outline else outcome.tables
    return TaskPackage(
        id=info.package_id,
        title=edit.title,
        question=edit.question,
        sql=edit.sql,
        dialect=info.source["database_type"],
        shape=outline.shape.value if outline else NOT_MEASURED,
        tables=tuple(
            TableState(
                name=name,
                rows=snapshot.get(name, {}).get("rows"),
                checksum=snapshot.get(name, {}).get("checksum"),
                signature=snapshot.get(name, {}).get("signature"),
            )
            for name in names
        ),
        snapshot=info.source.get("snapshot") or "",
        # With no outline nothing was measured, and the old figures are not carried over.
        facets=outline.facets.model_dump(mode="json") if outline else {"difficulty": NOT_MEASURED},
        columns=outcome.result.columns,
        rows=tuple(tuple(normalise(v) for v in row) for row in outcome.result.rows),
        checks=tuple(Check(**c.model_dump(mode="json")) for c in outcome.checks),
        advisory=tuple(Check(**c.model_dump(mode="json")) for c in outcome.advisory),
        provenance={
            "origin": info.origin,
            "edited_from": info.edited_from,
            "left_outline": outcome.left_outline,
            "refused_before": info.refused_before,
            "refused_by_solvers": info.refused_by_solvers,
            "database": info.source["database"],
            "signature": outline.signature if outline else None,
            "solver": info.solver,
            "solver_shown": info.solver_shown,
        },
        outline=outline.model_dump(mode="json") if outline else None,
    )
