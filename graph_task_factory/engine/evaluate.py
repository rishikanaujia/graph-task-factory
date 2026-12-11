"""Scoring solvers on tasks: which of them, given only a question, return the expected result.

A case is a question and the result its reference SQL returned. Each solver is
shown the database in its own way, writes SQL, and that SQL is run; whether it
solved the case is decided by comparing the two results and by nothing else
(SOL-5). Anything that cannot be judged is not solved, with its reason (SOL-6).

No solver is given the reference SQL, the expected result, or anything derived
from them: unlike the solver used in validation, which is shown a task's own
tables among distractors, a solver here has to find its tables in the whole
scope from the question alone. What each was shown is recorded, and when a
case's reference tables are known, so is whether they were among the tables
shown, which separates "did not find the tables" from "found them and wrote the
wrong SQL".

The three built-in solvers differ only in what they are shown:

- schema only: tables chosen by the words their names share with the question,
  with their columns;
- schema with values: the same tables, with the stored values of category columns;
- grounded: the tables the graph finds for the question, with values, and what
  grounding found: the stored values the question refers to, where each is
  held, and the joins between those tables.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from graph_task_factory.engine import sql
from graph_task_factory.engine.compare import same_answer
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import ConnectorError, SqlError
from graph_task_factory.engine.graph.store import GraphStore
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import DatabaseType, QueryResult
from graph_task_factory.engine.solvers import SolverKind, schema_text
from graph_task_factory.engine.solvers.grounding import describe, ground, tables_by_name
from graph_task_factory.engine.solvers.run import Readable, ask_and_run
from graph_task_factory.engine.stages.validate import scope_from_store
from graph_task_factory.utils import task_package

# Rows a solver's result may have, as for reference SQL.
MAX_ROWS = 500


@dataclass(frozen=True)
class Case:
    """One thing to solve. `tables` are the reference's tables when known; they are never shown to a solver."""

    id: str
    question: str
    expected: QueryResult
    tables: tuple[str, ...] = ()


@dataclass(frozen=True)
class Attempt:
    case: str
    solver: str
    solved: bool
    # "exact", "matches (other columns or repeated rows)", "a different result", or why it could not be judged.
    outcome: str
    sql: str
    shown: tuple[str, ...]
    # Whether every reference table was among those shown. None when the reference's tables are not known.
    covered: bool | None
    # False when the solver's model gave no usable answer at all.
    answered: bool = True


@dataclass
class Evaluation:
    provider: str
    model: str
    cases: list[Case] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)

    def solved_by(self, kind: SolverKind) -> int:
        return sum(a.solved for a in self.attempts if a.solver == kind.value)

    def as_data(self) -> dict[str, Any]:
        kinds = list(dict.fromkeys(a.solver for a in self.attempts))
        return {
            "solver_model": {"provider": self.provider, "model": self.model},
            "cases": len(self.cases),
            "solved": {k: sum(a.solved for a in self.attempts if a.solver == k) for k in kinds},
            "reference_tables_shown": {
                k: sum(bool(a.covered) for a in self.attempts if a.solver == k and a.covered is not None) for k in kinds
            },
            "attempts": [
                {
                    "case": a.case,
                    "solver": a.solver,
                    "solved": a.solved,
                    "outcome": a.outcome,
                    "sql": a.sql,
                    "tables_shown": list(a.shown),
                    "reference_tables_shown": a.covered,
                }
                for a in self.attempts
            ],
        }


def package_folders(folder: Path) -> list[Path]:
    """The folders of a package, a folder of packages, or a run's folder. Raises when there is none."""
    if (folder / "task.toml").is_file():
        folders = [folder]
    else:
        root = folder / "tasks" if (folder / "tasks").is_dir() else folder
        folders = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    if not folders:
        raise task_package.PackageError(f"{folder} holds no task packages")
    return folders


def cases_from_packages(folder: Path) -> list[Case]:
    """Cases from a package, a folder of packages, or a run's folder. Each package is checked as it is read."""
    cases = []
    for path in package_folders(folder):
        package = task_package.read(path)
        expected = QueryResult(columns=package.columns, rows=package.rows)
        cases.append(Case(package.id, package.question, expected, tuple(t.name for t in package.tables)))
    return cases


def shown_to(
    store: GraphStore, question: str, kind: SolverKind, hide_personal_names: bool = False
) -> tuple[list[str], str]:
    """The tables a solver of this kind is shown for a question, and the text it is given.

    With `hide_personal_names`, a column that is off limits is not named: not among a table's columns,
    and not as one side of a join.
    """
    if kind is SolverKind.GROUNDED:
        grounding = ground(store, question)
        if hide_personal_names:
            hidden = {(f.table, f.column) for f in store.column_facts() if f.off_limits}
            grounding.joins = [
                j
                for j in grounding.joins
                if (j["from_table"], j["from_column"]) not in hidden and (j["to_table"], j["to_column"]) not in hidden
            ]
        # A question that grounds to nothing still gets tables to look at.
        tables = sorted(grounding.table_names) or tables_by_name(store, question)
        return tables, schema_text(store, tables, kind, hide_personal_names) + "\n\n" + describe(grounding)
    tables = tables_by_name(store, question)
    return tables, schema_text(store, tables, kind, hide_personal_names)


def attempt(
    case: Case,
    kind: SolverKind,
    store: GraphStore,
    connector: Connector,
    solver: LLMClient,
    hide_personal_names: bool = False,
) -> Attempt:
    """One solver's one attempt at one case: the step an evaluation is made of.

    A step of its own so that an evaluation can be stored as it goes, stopped
    and carried on. `evaluate` is this in a loop and adds nothing to it.
    """
    database_type = DatabaseType(store.source()["database_type"])
    tables, text = shown_to(store, case.question, kind, hide_personal_names)
    scope = scope_from_store(store)
    run = ask_and_run(
        solver, case.question, text, database_type, connector, MAX_ROWS, Readable(scope.tables, scope.personal)
    )
    if run.result is None:
        solved, what = False, run.problem
    elif run.result.truncated:
        solved, what = False, f"more than {MAX_ROWS} rows, so it cannot be compared"
    else:
        how = same_answer(case.expected, run.result)
        solved = bool(how)
        what = "a different result" if not how else how if how == "exact" else f"matches ({how})"
    covered = set(case.tables) <= set(tables) if case.tables else None
    return Attempt(case.id, kind.value, solved, what, run.sql, tuple(tables), covered, run.answered)


@dataclass(frozen=True)
class Standing:
    """Whether a case can be judged now. `reason` says why not, and is empty when it can."""

    judged: bool
    reason: str = ""


def still_answers(
    reference_sql: str, expected: QueryResult, database_type: DatabaseType, connector: Connector
) -> Standing:
    """Whether a task's reference SQL still returns its recorded result on the database as it is now.

    A task's expected result is as the database was when the task was
    validated. When the data has changed since, a solver that writes exactly
    the right SQL returns something else, and would be counted as having
    failed. Such a task cannot be judged, and neither can one whose reference
    cannot be run: a check that cannot be carried out counts as failed.

    This is not a validation of the task: no other check runs. Nothing of it
    is shown to a solver.
    """
    try:
        reason = sql.not_read_only(sql.parse(reference_sql, database_type))
    except SqlError as e:
        return Standing(False, f"Its reference SQL cannot be read: {e}")
    if reason:
        return Standing(False, f"Its reference SQL is not one read-only query: {reason}")
    try:
        now = connector.run(reference_sql, MAX_ROWS)
    except ConnectorError as e:
        return Standing(False, f"Its reference SQL did not run: {e}")
    if now.truncated or not same_answer(expected, now):
        return Standing(False, "Its data has changed: its reference SQL no longer returns the recorded result.")
    return Standing(True)


def evaluate(
    cases: Iterable[Case],
    store: GraphStore,
    connector: Connector,
    solver: LLMClient,
    kinds: Iterable[SolverKind] = tuple(SolverKind),
) -> Evaluation:
    """Have each kind of solver attempt each case once."""
    outcome = Evaluation(provider=solver.provider, model=solver.model, cases=list(cases))
    for case in outcome.cases:
        for kind in kinds:
            outcome.attempts.append(attempt(case, kind, store, connector, solver))
    return outcome
