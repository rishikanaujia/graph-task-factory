"""Scoring solvers: the result decides, a solver finds its own tables, and what cannot be judged is not solved."""

from __future__ import annotations

from pathlib import Path

import pytest

from graph_task_factory.engine import cli
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.evaluate import (
    Case,
    Evaluation,
    Standing,
    attempt,
    cases_from_packages,
    evaluate,
    shown_to,
    still_answers,
)
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm import KeyedLLM
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, QueryResult
from graph_task_factory.engine.solvers import Solved, SolverKind
from graph_task_factory.utils import task_package
from graph_task_factory.utils.task_package import Check, PackageError, TableState, TaskPackage

QUESTION = "How many orders were placed by Phone?"
SQL = "SELECT COUNT(*) FROM orders WHERE channel = 'Phone'"
EXPECTED = QueryResult(columns=("n",), rows=((150,),))


def score(sales_paths: tuple[Path, Path], solver: KeyedLLM, case: Case, kinds=tuple(SolverKind)) -> Evaluation:  # noqa: ANN001
    db, store_path = sales_paths
    with (
        GraphStore.open(store_path) as store,
        connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector,
    ):
        return evaluate([case], store, connector, solver, kinds)


def case(**changes: object) -> Case:
    return Case(**({"id": "t1", "question": QUESTION, "expected": EXPECTED, "tables": ("orders",)} | changes))


def test_a_solver_whose_sql_returns_the_expected_result_solved_it(sales_paths: tuple[Path, Path]) -> None:
    """Each of the three kinds is asked once; the result decides, whatever the SQL looks like."""
    other_way = "SELECT SUM(CASE WHEN channel = 'Phone' THEN 1 ELSE 0 END) FROM orders"
    outcome = score(sales_paths, KeyedLLM({QUESTION: Solved(sql=other_way)}), case())
    assert [(a.solver, a.solved, a.outcome) for a in outcome.attempts] == [
        ("schema only", True, "exact"),
        ("schema with values", True, "exact"),
        ("grounded", True, "exact"),
    ]
    assert outcome.as_data()["solved"] == {"schema only": 1, "schema with values": 1, "grounded": 1}


def test_a_different_result_is_not_solved(sales_paths: tuple[Path, Path]) -> None:
    """SQL that runs and returns something else."""
    wrong = "SELECT COUNT(*) FROM orders WHERE channel = 'Web' AND status = 'OPEN'"
    outcome = score(sales_paths, KeyedLLM({QUESTION: Solved(sql=wrong)}), case(), [SolverKind.GROUNDED])
    assert [(a.solved, a.outcome) for a in outcome.attempts] == [(False, "a different result")]


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (Solved(sql="DELETE FROM orders"), "refused:"),
        # A table that is not one of the scope's is refused before anything is sent, as for reference SQL.
        (Solved(sql="SELECT COUNT(*) FROM no_such_table"), "refused: The SQL reads tables that are not in the scope"),
        (Solved(sql="SELECT FROM WHERE"), "unreadable SQL:"),
        (LLMError("the model timed out"), "no answer: the model timed out"),
        (Solved(sql="SELECT o.order_ref, c.customer_ref FROM orders o, customers c"), "more than 500 rows"),
    ],
)
def test_what_cannot_be_judged_is_not_solved_and_says_why(
    sales_paths: tuple[Path, Path], answer: Solved | Exception, outcome: str
) -> None:
    """SQL that writes is never run; SQL that fails, cannot be read, or returns too much, and no answer at all."""
    result = score(sales_paths, KeyedLLM({QUESTION: answer}), case(), [SolverKind.SCHEMA_ONLY])
    (attempt,) = result.attempts
    assert not attempt.solved and attempt.outcome.startswith(outcome)


def test_a_solver_is_never_shown_the_reference_or_the_expected_result(sales_paths: tuple[Path, Path]) -> None:
    """Nothing of the reference SQL or the expected result is in any prompt; the question is.

    (The grounded solver is shown how many rows hold a value, which is a fact of the graph and not the
    expected result; the solver still has to write SQL that returns it.)
    """
    solver = KeyedLLM({QUESTION: Solved(sql=SQL)})
    marked = case(expected=QueryResult(columns=("secret_total",), rows=((150, "secret value"),)))
    score(sales_paths, solver, marked)
    assert len(solver.calls) == 3
    for call in solver.calls:
        assert QUESTION in call.prompt
        assert "secret" not in call.prompt and "COUNT(*)" not in call.prompt and "SELECT" not in call.prompt


def test_each_kind_is_shown_what_its_name_says(sales_paths: tuple[Path, Path]) -> None:
    """Schema only: columns. With values: stored values too. Grounded: also where the question's value is held."""
    with GraphStore.open(sales_paths[1]) as store:
        _, plain = shown_to(store, QUESTION, SolverKind.SCHEMA_ONLY)
        _, with_values = shown_to(store, QUESTION, SolverKind.SCHEMA_WITH_VALUES)
        tables, grounded = shown_to(store, QUESTION, SolverKind.GROUNDED)
    assert "Table orders:" in plain and "'Phone'" not in plain
    assert "values: " in with_values and "'Phone'" in with_values
    assert "orders.channel = 'Phone' (150 rows)" in grounded and "orders" in tables
    # A personal-data column is named and its values are shown to no kind of solver.
    assert "example.com" not in plain + with_values + grounded


def test_whether_the_reference_tables_were_shown_is_recorded(sales_paths: tuple[Path, Path]) -> None:
    """Known reference tables: covered or not. Unknown: neither."""
    solver = KeyedLLM({}, default=Solved(sql="SELECT 1"))
    found = score(sales_paths, solver, case(), [SolverKind.GROUNDED]).attempts[0]
    assert found.covered is True
    elsewhere = score(sales_paths, solver, case(tables=("orders", "not_a_table")), [SolverKind.GROUNDED]).attempts[0]
    assert elsewhere.covered is False
    assert score(sales_paths, solver, case(tables=()), [SolverKind.GROUNDED]).attempts[0].covered is None


@pytest.fixture
def run_folder(tmp_path: Path) -> Path:
    """A run's folder holding one sound package for the question above."""
    package = TaskPackage(
        id="run-001",
        title="Phone orders",
        question=QUESTION,
        sql=SQL,
        dialect="sqlite",
        shape="filter",
        tables=(TableState(name="orders"),),
        snapshot="s-0000000",
        facets={},
        columns=("n",),
        rows=((150,),),
        checks=(Check(name="sql_is_one_read_only_query", passed=True, detail="A single SELECT."),),
    )
    task_package.write(tmp_path / "run" / "tasks" / "001-phone-orders", package)
    return tmp_path / "run"


def test_cases_come_from_a_package_a_tasks_folder_or_a_run(run_folder: Path, tmp_path: Path) -> None:
    """All three give the same case; a damaged package is refused, and so is a folder with none."""
    for folder in (run_folder, run_folder / "tasks", run_folder / "tasks" / "001-phone-orders"):
        (found,) = cases_from_packages(folder)
        assert (found.id, found.question, found.tables) == ("run-001", QUESTION, ("orders",))
        assert found.expected.rows == ((150,),)
    (tmp_path / "empty").mkdir()
    with pytest.raises(PackageError, match="holds no task packages"):
        cases_from_packages(tmp_path / "empty")
    (run_folder / "tasks" / "001-phone-orders" / "expected" / "result.sha256").write_text("0\n")
    with pytest.raises(PackageError, match="does not match its recorded hash"):
        cases_from_packages(run_folder)


def test_the_evaluate_command_scores_each_solver_and_writes_the_record(
    sales_paths: tuple[Path, Path],
    run_folder: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Two solvers asked for: a line for each with what it solved, and the same in the JSON written."""
    db, store = sales_paths
    monkeypatch.setattr(cli, "client_for", lambda role, settings: KeyedLLM({QUESTION: Solved(sql=SQL)}))
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "evaluation.json"
    args = ["evaluate", str(run_folder), "--type", "sqlite", "--database", str(db), "--store", str(store)]
    args += ["--solver", "schema-only", "--solver", "grounded", "--out", str(out)]
    assert cli.main(args) == cli.EXIT_OK
    printed = capsys.readouterr().out
    assert "schema only         solved 1 of 1; shown the reference's tables for 1 of 1" in printed
    assert "grounded            solved 1 of 1" in printed and "schema with values" not in printed
    import json

    record = json.loads(out.read_text())
    assert record["solved"] == {"schema only": 1, "grounded": 1} and record["cases"] == 1
    assert record["attempts"][0]["sql"] == SQL and record["attempts"][0]["tables_shown"]


def test_one_attempt_alone_is_what_the_loop_decides(sales_paths: tuple[Path, Path]) -> None:
    """An evaluation stored as it goes makes one attempt at a time; each is what `evaluate` would have made."""
    db, store_path = sales_paths
    solver = KeyedLLM({QUESTION: Solved(sql=SQL)})
    whole = score(sales_paths, solver, case())
    with (
        GraphStore.open(store_path) as store,
        connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector,
    ):
        alone = [attempt(case(), kind, store, connector, solver) for kind in SolverKind]
    assert alone == whole.attempts and all(a.solved for a in alone)


def test_a_task_whose_reference_no_longer_returns_its_result_cannot_be_judged(sales_paths: tuple[Path, Path]) -> None:
    """The reference is run again on the database as it is. The same result: judged. Another, as when the data
    has changed since: not judged, and so with SQL that cannot be read, is not read-only, or does not run."""
    db, _ = sales_paths
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector:

        def standing(sql: str, expected: QueryResult = EXPECTED):  # noqa: ANN202
            return still_answers(sql, expected, DatabaseType.SQLITE, connector)

        assert standing(SQL) == Standing(True)
        changed = standing(SQL, QueryResult(columns=("n",), rows=((149,),)))
        assert (changed.judged, changed.reason.startswith("Its data has changed")) == (False, True)
        for sql, said in (
            ("SELECT FROM WHERE", "cannot be read"),
            ("DELETE FROM orders", "not one read-only query"),
            ("SELECT * FROM no_such_table", "did not run"),
        ):
            found = standing(sql)
            assert not found.judged and said in found.reason, sql
        # Nothing was deleted by the statement that was refused.
        assert standing(SQL).judged


def test_an_evaluation_keeps_marked_columns_names_from_its_solvers_when_asked_to(
    sales_paths: tuple[Path, Path],
) -> None:
    """A question about customers, whose email column is marked as personal data. As it was, each kind of
    solver was shown the column's name whatever the workspace had set, where a run and an edit hid it. Asked
    to hide names, no kind is shown it, in the tables or among the joins."""
    asked = "How many customers are there in each segment?"
    with GraphStore.open(sales_paths[1]) as store:
        named = [shown_to(store, asked, kind)[1] for kind in SolverKind]
        hidden = [shown_to(store, asked, kind, hide_personal_names=True)[1] for kind in SolverKind]
    assert all("Table customers:" in text for text in named + hidden)
    assert all("email" in text for text in named)
    assert not any("email" in text for text in hidden)
