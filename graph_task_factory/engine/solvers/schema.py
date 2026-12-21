"""The schema solvers: a model given a question and a description of some tables.

What a solver is shown decides what its agreement is worth. Shown only the
tables a task uses, it would not have to choose between them, and choosing is
much of what makes a warehouse hard. Shown all of a large scope, a small model
cannot read it. So a solver is shown the task's tables together with
distractors: other tables that hold the values the task filters on, which are
the ones a wrong answer would use, and tables joined to the task's own. What it
was shown is recorded with every run.

This is weaker than searching the whole scope, and the evidence says so. When
solvers are scored (engine/evaluate.py) they are not given a task's tables at
all: each finds its own, and the grounded solver finds them in the graph.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from graph_task_factory.engine.graph.store import GraphStore, usable_join
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import DatabaseType
from graph_task_factory.engine.stages.outline import Outline

# Tables a solver is shown at most. A starting value: enough to offer real
# alternatives, few enough for a small model's context.
TABLES_SHOWN = 10
# Values listed for a column, for the solver that is shown values.
VALUES_SHOWN = 30
DIALECT_NAMES = {DatabaseType.MYSQL: "MySQL", DatabaseType.POSTGRESQL: "PostgreSQL", DatabaseType.SQLITE: "SQLite"}

SOLVER_SYSTEM = """You answer a question about a database by writing one SQL SELECT.

- Dialect: {dialect}. One SELECT and nothing else.
- Use only the tables and columns listed, spelled exactly as listed. Not every table listed is needed.
- When a column's stored values are listed, compare with one of them exactly as written.
- When stored values the question refers to are listed with their columns, filter on those columns with those values.
- Return what the question asks for, and only that."""


class SolverKind(StrEnum):
    SCHEMA_ONLY = "schema only"
    SCHEMA_WITH_VALUES = "schema with values"
    # Also given what the graph finds for the question (solvers/grounding.py).
    GROUNDED = "grounded"


class Solved(BaseModel):
    """A solver's answer."""

    model_config = ConfigDict(extra="forbid")
    sql: str = Field(min_length=1)


def tables_to_show(store: GraphStore, outline: Outline, limit: int = TABLES_SHOWN) -> list[str]:
    """The task's tables and distractors, in a fixed order that does not give the task's tables away."""
    values = [v for f in outline.filters for v in f.compared]
    return tables_among_distractors(store, list(outline.tables), values, limit)


def tables_among_distractors(
    store: GraphStore, own: list[str], values: list[str], limit: int = TABLES_SHOWN
) -> list[str]:
    """The tables a task reads and distractors, for a task known by its tables and the values it filters on.

    Distractors are, first, other tables that hold a value the task filters on,
    then tables a trusted join connects to the task's tables. The result is
    sorted by name, so the task's own tables are not listed first.
    """
    distractors: list[str] = []

    def add(table: str) -> None:
        if table not in own and table not in distractors:
            distractors.append(table)

    for value in values:
        for home in store.find_value(value):
            add(home.table)
    for table in own:
        for j in (j for j in store.joins(table) if usable_join(j, 0.8)):
            add(j["to_table"] if j["from_table"] == table else j["from_table"])
    return sorted(own + distractors[: max(0, limit - len(own))])


def schema_text(store: GraphStore, tables: list[str], kind: SolverKind, hide_personal_names: bool = False) -> str:
    """The tables as a solver is shown them: columns with types, and for the
    solver with values, the stored values of code and category columns.

    A column marked as personal data is named, so that a join on it can be
    written, and its values are never shown. With `hide_personal_names` it is
    not named either.
    """
    schema = {t.name: t for t in store.read_schema().tables}
    lines = []
    for name in tables:
        types = {c.name: c.native_type for c in schema[name].columns}
        lines.append(f"Table {name}:")
        for fact in store.column_facts(name):
            if fact.personal_data and hide_personal_names:
                continue
            line = f"  {fact.column} {types.get(fact.column, '')}"
            if kind is not SolverKind.SCHEMA_ONLY and fact.indexed and fact.role == "category":
                values = [v for v, _ in store.values_of(name, fact.column)]
                if len(values) <= VALUES_SHOWN:
                    line += " values: " + ", ".join(repr(v) for v in values)
            lines.append(line)
    return "\n".join(lines)


def solve(solver: LLMClient, question: str, schema: str, database_type: DatabaseType) -> str:
    """The SQL a solver writes for a question. Raises `LLMError` when it gives no usable answer."""
    answer = solver.generate(
        system=SOLVER_SYSTEM.format(dialect=DIALECT_NAMES[database_type]),
        prompt=f"{schema}\n\nQuestion: {question}",
        schema=Solved,
    )
    return answer.sql.strip().rstrip(";").strip()
