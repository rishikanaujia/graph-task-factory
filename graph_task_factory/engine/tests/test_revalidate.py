"""Checking a package again: sound, stale, or no longer reproducing its result."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from graph_task_factory.engine import cli
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm import KeyedLLM
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.revalidate import revalidate
from graph_task_factory.engine.solvers import Solved
from graph_task_factory.utils import task_package
from graph_task_factory.utils.task_package import Check, TableState, TaskPackage

SQL = (
    "SELECT r.region_name, SUM(o.amount) AS total FROM orders o "
    "JOIN customers c ON c.customer_ref = o.customer_ref JOIN regions r ON r.region_cd = c.region_cd "
    "WHERE o.channel = 'Web' AND c.segment = 'ENT' GROUP BY r.region_name"
)
QUESTION = "For orders placed on the web by enterprise customers, what is the total amount for each region?"


@pytest.fixture
def packaged(sales_paths: tuple[Path, Path], tmp_path: Path) -> Path:
    """A sound package for a task on the sales database, with its tables' state taken from the graph."""
    with GraphStore.open(sales_paths[1]) as store:
        states = {t["name"]: t for t in store.snapshot_tables()}
        snapshot = store.source()["snapshot"]
    package = TaskPackage(
        id="run-001",
        title="Web totals by region",
        question=QUESTION,
        sql=SQL,
        dialect="sqlite",
        shape="aggregate",
        tables=tuple(
            TableState(name=n, rows=states[n]["rows"], checksum=states[n]["checksum"], signature=states[n]["signature"])
            for n in ("orders", "customers", "regions")
        ),
        snapshot=snapshot,
        facets={},
        columns=("region_name", "total"),
        rows=(("North", 1700.0),),
        checks=(Check(name="sql_is_one_read_only_query", passed=True, detail="A single SELECT."),),
    )
    return task_package.write(tmp_path / "001-web-totals", package)


def check_again(sales_paths: tuple[Path, Path], folder: Path, solver: KeyedLLM | None = None):  # noqa: ANN201
    db, store_path = sales_paths
    with (
        GraphStore.open(store_path) as store,
        connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector,
    ):
        return revalidate(folder, store, connector, solver)


def test_a_sound_package_on_unchanged_data_is_valid(sales_paths: tuple[Path, Path], packaged: Path) -> None:
    """Nothing changed, the eight checks that need no model pass, and the expected result comes back."""
    outcome = check_again(sales_paths, packaged)
    assert outcome.ok and outcome.changed == {} and outcome.reproduced is True
    assert len(outcome.checks) == 8 and all(c.passed for c in outcome.checks)
    assert not outcome.solver_agreement_run


def test_with_a_solver_the_question_is_tested_again(sales_paths: tuple[Path, Path], packaged: Path) -> None:
    """Given a solver, solver agreement runs as the ninth check; a solver that reads it otherwise fails the package."""
    agreeing = KeyedLLM({QUESTION: Solved(sql=SQL)})
    outcome = check_again(sales_paths, packaged, agreeing)
    assert outcome.ok and outcome.solver_agreement_run and outcome.checks[-1].name == "solvers_agree"
    disagreeing = KeyedLLM({}, default=Solved(sql="SELECT kind, COUNT(*) FROM lonely GROUP BY kind"))
    outcome = check_again(sales_paths, packaged, disagreeing)
    assert not outcome.ok and not outcome.checks[-1].passed


def test_data_that_changed_makes_the_package_stale(sales_paths: tuple[Path, Path], packaged: Path) -> None:
    """One order changed: the table is reported, the result no longer matches, and the package is not valid."""
    conn = sqlite3.connect(sales_paths[0])
    conn.execute("UPDATE orders SET amount = amount + 1000 WHERE order_ref = 'O0000'")
    conn.commit()
    conn.close()
    outcome = check_again(sales_paths, packaged)
    assert outcome.changed == {"orders": "its contents changed"}
    assert outcome.reproduced is False and not outcome.ok


def test_a_change_that_does_not_touch_the_result_still_makes_it_stale(
    sales_paths: tuple[Path, Path], packaged: Path
) -> None:
    """A region renamed that the task does not return: the result is reproduced, and the package is still stale."""
    conn = sqlite3.connect(sales_paths[0])
    conn.execute("UPDATE regions SET region_name = 'Isles' WHERE region_cd = 'IS'")
    conn.commit()
    conn.close()
    outcome = check_again(sales_paths, packaged)
    assert outcome.changed == {"regions": "its contents changed"} and outcome.reproduced is True and not outcome.ok


def test_a_table_whose_columns_changed_or_that_is_gone_is_reported(
    sales_paths: tuple[Path, Path], packaged: Path
) -> None:
    """A column added to one table and another table dropped: each said in its own words."""
    conn = sqlite3.connect(sales_paths[0])
    conn.execute("ALTER TABLE customers ADD COLUMN tier TEXT")
    conn.execute("DROP TABLE regions")
    conn.commit()
    conn.close()
    outcome = check_again(sales_paths, packaged)
    assert outcome.changed == {"customers": "its columns changed", "regions": "no longer exists"}
    assert not outcome.ok


def test_a_package_whose_sql_no_longer_gives_its_result_is_not_valid(
    sales_paths: tuple[Path, Path], packaged: Path
) -> None:
    """The stored expected result is not what the SQL returns: said plainly, though no table changed."""
    package = task_package.read(packaged)
    wrong = package.model_copy(update={"rows": (("North", 1.0),)})
    folder = task_package.write(packaged.parent / "002-wrong", wrong)
    outcome = check_again(sales_paths, folder)
    assert outcome.changed == {} and outcome.reproduced is False and not outcome.ok


def test_the_validate_command_says_valid_stale_or_broken(
    sales_paths: tuple[Path, Path], packaged: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """ "Valid." for a sound package; exit 1 naming the changed table for a stale one; an error for a broken one."""
    db, store = sales_paths
    args = [
        "validate",
        str(packaged),
        "--type",
        "sqlite",
        "--database",
        str(db),
        "--store",
        str(store),
        "--without-solver",
    ]
    assert cli.main(args) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "The 3 tables it reads are as they were" in out and "returned the expected result again (1 rows)" in out
    assert "not run  solvers_agree" in out and out.rstrip().endswith("Valid.")

    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM orders WHERE order_ref = 'O0001'")
    conn.commit()
    conn.close()
    assert cli.main(args) == cli.EXIT_FAILED
    out = capsys.readouterr().out
    assert "Stale: the data has changed" in out and "orders: its contents changed" in out and "Not valid" in out

    (packaged / "evidence.json").unlink()
    assert cli.main(args) == cli.EXIT_FAILED
    assert "is missing evidence.json" in capsys.readouterr().err
