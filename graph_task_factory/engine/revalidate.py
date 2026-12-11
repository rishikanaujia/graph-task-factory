"""Check an existing task package again, against the database as it is now.

Three questions, in order:

1. Is the package itself sound? (`task_package.read` refuses one that is not.)
2. Has the data moved? Each table the task reads is compared with its state in
   the package: its shape, its row count and its checksum. A task whose tables
   changed is stale: its expected result may no longer hold.
3. Do the checks still pass, and does the reference SQL still return the
   expected result?

The deterministic checks need no model. Solver agreement needs one; without a
solver it is reported as not run, never as passed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from graph_task_factory.engine.checks import HARD_CHECKS, CheckResult, Context, Draft, Limits, solvers_agree
from graph_task_factory.engine.compare import same_result
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.graph.store import GraphStore
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import QueryResult
from graph_task_factory.engine.recheck import TablesNow
from graph_task_factory.engine.solvers import SolverKind, schema_text, tables_to_show
from graph_task_factory.engine.stages.outline import Outline
from graph_task_factory.engine.stages.validate import scope_from_store
from graph_task_factory.utils import task_package
from graph_task_factory.utils.task_package import TaskPackage


@dataclass
class Revalidation:
    package: TaskPackage
    # Tables whose state differs from the package's, each with what changed.
    changed: dict[str, str] = field(default_factory=dict)
    checks: list[CheckResult] = field(default_factory=list)
    # Whether the reference SQL returned the package's expected result. None when it was not run.
    reproduced: bool | None = None
    # Whether solver agreement was run this time.
    solver_agreement_run: bool = False

    @property
    def ok(self) -> bool:
        """Nothing changed, every check that ran passed, and the expected result was reproduced."""
        return not self.changed and self.reproduced is True and all(c.passed for c in self.checks)


def table_changes(connector: Connector, package: TaskPackage) -> dict[str, str]:
    """For each table the task reads: what differs now from the state recorded in the package.

    The rule is `recheck.TablesNow`, which the application's checks use too.
    """
    return TablesNow(connector).changes(package)


def revalidate(
    folder: Path,
    store: GraphStore,
    connector: Connector,
    solver: LLMClient | None = None,
    limits: Limits | None = None,
) -> Revalidation:
    """Re-check the package in `folder`. Raises `task_package.PackageError` if it is not a usable package."""
    package = task_package.read(folder)
    outcome = Revalidation(package=package, changed=table_changes(connector, package))
    outline = Outline.model_validate(package.outline) if package.outline else None
    context = Context(connector=connector, scope=scope_from_store(store), limits=limits or Limits(), outline=outline)
    if solver is not None:
        kind = SolverKind.SCHEMA_WITH_VALUES
        shown = tables_to_show(store, outline) if outline else [t.name for t in package.tables]
        context.solver, context.solver_schema = solver, schema_text(store, shown, kind)
        context.solver_shown = {"kind": kind.value, "tables": shown}
    draft = Draft(question=package.question, sql=package.sql)
    for name, check in HARD_CHECKS:
        if name == solvers_agree.NAME and solver is None:
            continue
        if name == solvers_agree.NAME:
            outcome.solver_agreement_run = True
        result = check(draft, context)
        outcome.checks.append(result)
        if not result.passed:
            break
    if context.result is not None:
        expected = QueryResult(columns=package.columns, rows=package.rows)
        outcome.reproduced = same_result(expected, context.result)
    return outcome
