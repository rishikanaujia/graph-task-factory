"""Solvers: given a question and a schema, write SQL. They never see the reference SQL or the expected result.

Three kinds, differing only in what they are shown:

- schema only: the tables and their columns;
- schema with values: the same, plus the stored values of code and category columns;
- grounded: the same, plus what the graph finds for the question (grounding.py).
"""

from __future__ import annotations

from graph_task_factory.engine.solvers.schema import (
    SOLVER_SYSTEM,
    Solved,
    SolverKind,
    schema_text,
    solve,
    tables_among_distractors,
    tables_to_show,
)

__all__ = [
    "SOLVER_SYSTEM",
    "SolverKind",
    "Solved",
    "schema_text",
    "solve",
    "tables_among_distractors",
    "tables_to_show",
]
