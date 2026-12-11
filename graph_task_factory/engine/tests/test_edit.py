"""A person's edit of a task: the same nine checks, the outline only while the SQL still is it. Models are scripted."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from graph_task_factory.engine import edit as editing
from graph_task_factory.engine.checks import HARD_CHECKS
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm import KeyedLLM
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.solvers import Solved
from graph_task_factory.engine.stages.outline import Outline, OutlineOptions, draw_outlines
from graph_task_factory.engine.tests.test_pipeline import sql_for
from graph_task_factory.utils import task_package

# A task nobody drew: the customers of one segment. It reads one table and filters on a stored value.
OFF_SQL = "SELECT DISTINCT customers.customer_name FROM customers WHERE customers.segment = 'GOV'"
OFF_QUESTION = "Which customers are in the government segment?"


@dataclass
class Opened:
    store: GraphStore
    connector: Connector
    outline: Outline

    def check(self, edit: editing.Edit, solver: KeyedLLM, outline: Outline | None = None, **kw: object):  # noqa: ANN201
        return editing.check(edit, outline or self.outline, self.store, self.connector, solver, **kw)  # type: ignore[arg-type]


@pytest.fixture
def opened(sales_paths: tuple[Path, Path]) -> Iterator[Opened]:
    """The sales database and its graph, with an outline that is not about customers alone."""
    db, store_path = sales_paths
    with (
        GraphStore.open(store_path) as store,
        connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector,
    ):
        drawn = draw_outlines(store, OutlineOptions(count=8)).outlines
        yield Opened(store, connector, next(o for o in drawn if set(o.tables) != {"customers"}))


def answering(question: str, sql: str) -> KeyedLLM:
    """A solver that writes `sql` when asked `question`, and finds nothing otherwise."""
    return KeyedLLM({question: Solved(sql=sql)}, default=Solved(sql="SELECT 'no idea' AS answer"), model="solver-model")


INFO = editing.EditInfo(
    package_id="edit-1",
    edited_from="run-001",
    source={"database_type": "sqlite", "database": "sales", "snapshot": "snap"},
    solver="scripted solver-model",
    solver_shown="schema with values",
    refused_before=3,
    refused_by_solvers=2,
)


def test_an_edit_that_keeps_the_sql_is_checked_against_the_outline_and_keeps_its_facets(
    opened: Opened, tmp_path: Path
) -> None:
    """A reworded question over the outline's SQL: all nine checks, the outline's among them, and the facets stay."""
    question = "Reworded: what does the data show here?"
    edit = editing.Edit(title="A new title", question=question, sql=sql_for(opened.outline))
    outcome = opened.check(edit, answering(question, edit.sql))
    assert outcome.accepted and outcome.status == "accepted" and not outcome.left_outline
    assert [c.name for c in outcome.checks] == [name for name, _ in HARD_CHECKS]
    followed = next(c for c in outcome.checks if c.name == "sql_follows_the_outline")
    assert followed.detail.startswith("Reads the outline's")
    assert outcome.outline == opened.outline and outcome.result is not None and outcome.result.rows
    assert [c.name for c in outcome.advisory] == ["not_trivial"]

    package = editing.package(outcome, INFO, opened.store)
    assert package.title == "A new title" and package.question == question
    assert package.shape == opened.outline.shape.value
    assert package.facets["difficulty"] == opened.outline.facets.difficulty
    assert package.outline is not None and [t.name for t in package.tables] == list(opened.outline.tables)
    assert package.provenance["origin"] == "edited" and package.provenance["edited_from"] == "run-001"
    assert (package.provenance["refused_before"], package.provenance["refused_by_solvers"]) == (3, 2)
    again = task_package.read(task_package.write(tmp_path / "p", package))
    assert again.question == question and again.outline == package.outline


def test_an_edit_whose_sql_leaves_the_outline_has_none_and_is_not_refused_for_that(
    opened: Opened, tmp_path: Path
) -> None:
    """Other tables than the outline's: the outline check has nothing to follow, and nothing is measured."""
    edit = editing.Edit(title="Government customers", question=OFF_QUESTION, sql=OFF_SQL)
    outcome = opened.check(edit, answering(OFF_QUESTION, OFF_SQL))
    assert outcome.accepted and outcome.left_outline and outcome.outline is None
    assert [c.name for c in outcome.checks] == [name for name, _ in HARD_CHECKS]
    assert next(c for c in outcome.checks if c.name == "sql_follows_the_outline").detail == "No outline to follow."
    assert outcome.tables == ["customers"]

    package = editing.package(outcome, INFO, opened.store)
    assert package.outline is None and package.shape == task_package.NOT_MEASURED
    assert package.facets == {"difficulty": task_package.NOT_MEASURED}
    assert [t.name for t in package.tables] == ["customers"] and package.tables[0].rows == 60
    assert package.provenance["left_outline"] is True and "signature" in package.provenance
    again = task_package.read(task_package.write(tmp_path / "p", package))
    assert again.outline is None and "signature" not in again.provenance


def test_a_task_with_no_outline_is_edited_with_none_and_did_not_leave_one(opened: Opened) -> None:
    """A revision already beyond its outline is edited again: no outline, and it is not said to have left one."""
    edit = editing.Edit(title="Government customers", question=OFF_QUESTION, sql=OFF_SQL)
    outcome = editing.check(edit, None, opened.store, opened.connector, answering(OFF_QUESTION, OFF_SQL))
    assert outcome.accepted and outcome.outline is None and not outcome.left_outline


@pytest.mark.parametrize(
    ("question", "sql", "refused_by"),
    [
        (OFF_QUESTION, "DELETE FROM customers", "sql_is_one_read_only_query"),
        (OFF_QUESTION, "SELECT FROM WHERE", "sql_is_one_read_only_query"),
        (f"Run {OFF_SQL}", OFF_SQL, "question_has_no_solution"),
        (OFF_QUESTION, "SELECT DISTINCT email FROM customers WHERE segment = 'GOV'", "sql_uses_only_the_scope"),
        (OFF_QUESTION, "SELECT thing FROM lonely JOIN customers ON lonely.kind = customers.segment", "joins_are_sound"),
        (OFF_QUESTION, "SELECT customer_name FROM customers WHERE segment = 'NOBODY'", "result_is_meaningful"),
    ],
)
def test_each_check_still_refuses_an_edit_and_no_solver_is_asked(
    opened: Opened, question: str, sql: str, refused_by: str
) -> None:
    """An edit broken in one way is refused by the check for that way, as a generated task is, before any model."""
    solver = answering(question, sql)
    outcome = opened.check(editing.Edit(title="T", question=question, sql=sql), solver)
    assert not outcome.accepted and outcome.failed_check == refused_by and outcome.reason
    assert outcome.status == "rejected by the checks" and outcome.result is None and not solver.calls
    with pytest.raises(ValueError, match="Only an accepted edit"):
        editing.package(outcome, INFO, opened.store)


def test_an_edit_the_solvers_do_not_reach_is_refused_by_solver_agreement(opened: Opened) -> None:
    """Every other check passes and the solvers return something else: unsolved or ambiguous, never accepted."""
    edit = editing.Edit(title="T", question=OFF_QUESTION, sql=OFF_SQL)
    lost = KeyedLLM({}, default=Solved(sql="SELECT nothing_here FROM nowhere"))
    assert opened.check(edit, lost).status == "unsolved"
    rival = KeyedLLM({}, default=Solved(sql="SELECT kind, COUNT(*) AS n FROM lonely GROUP BY kind"))
    outcome = opened.check(edit, rival)
    assert outcome.status == "ambiguous" and outcome.failed_check == "solvers_agree" and not outcome.accepted


def test_a_solver_is_given_the_question_and_tables_to_choose_among_and_never_the_edits_sql(opened: Opened) -> None:
    """What reaches the solver's model is the question and a schema with distractors; the reference SQL is not in it."""
    solver = answering(OFF_QUESTION, OFF_SQL)
    outcome = opened.check(editing.Edit(title="T", question=OFF_QUESTION, sql=OFF_SQL), solver)
    assert outcome.accepted and solver.calls
    agreed = next(c for c in outcome.checks if c.name == "solvers_agree")
    for call in solver.calls:
        assert OFF_QUESTION in call.prompt and OFF_SQL not in call.prompt and OFF_SQL not in call.system
    shown = agreed.data["shown"]["tables"]
    assert "customers" in shown and len(shown) > 1
