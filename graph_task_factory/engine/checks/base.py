"""What every check returns, and what every check is given.

A check is a small module with one function. It returns a `CheckResult`, never
a bare true or false and never a printed message, so that a task's evidence can
say what was checked, what was found, and with which figures.

A check that cannot be carried out has not passed. Each check turns its own
failures to decide (a query that will not run, SQL that cannot be read) into a
failed result with the reason; none lets an error through as a pass (VAL-11).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict

from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import DatabaseType, QueryResult
from graph_task_factory.engine.stages.outline import Outline


class CheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    passed: bool
    # One sentence a person can read, and that is sent back to the author when the check fails.
    detail: str
    # Figures behind the sentence, for the evidence file.
    data: dict[str, object] = {}


class Draft(BaseModel):
    """What the author wrote: a question and the SQL that answers it."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    question: str
    sql: str


@dataclass(frozen=True)
class TrustedJoin:
    """A join the graph accepts, as a pair of (table, column), with which side is unique."""

    many: tuple[str, str]
    one: tuple[str, str]
    # False for a join with no unique side: each side repeats its values.
    has_unique_side: bool


@dataclass
class Scope:
    """What a task may use, read from the graph once for a run."""

    database_type: DatabaseType
    # table -> its columns.
    tables: dict[str, set[str]]
    # (table, column) marked as personal data.
    personal: set[tuple[str, str]]
    joins: list[TrustedJoin]

    def join_between(self, a: tuple[str, str], b: tuple[str, str]) -> TrustedJoin | None:
        for j in self.joins:
            if {j.many, j.one} == {a, b}:
                return j
        return None


@dataclass(frozen=True)
class Limits:
    """Limits on what validating one task may cost. Starting values."""

    # A task whose result has more rows than this is rejected: too large to be an expected result.
    max_result_rows: int = 500
    # Times the reference SQL is run to see that its result does not change.
    stable_runs: int = 3
    # Solver runs per task, and how many must reach the reference result (VAL-8).
    solver_runs: int = 3
    solvers_required: int = 2


@dataclass
class Context:
    """Everything a check may need. Results of running the SQL are kept here so
    that later checks do not run it again."""

    connector: Connector
    scope: Scope
    limits: Limits = field(default_factory=Limits)
    # The outline the task was written for, when there is one. A task edited by
    # a person, or validated again from its package, has none.
    outline: Outline | None = None
    # The model that plays the solver, and the tables it is shown, as text. With
    # no solver the agreement check fails: it cannot be skipped.
    solver: LLMClient | None = None
    solver_schema: str = ""
    # What the solver was shown, for the evidence: which kind and which tables.
    solver_shown: dict[str, object] = field(default_factory=dict)
    # The reference SQL's result, set by the first check that runs it.
    result: QueryResult | None = None
