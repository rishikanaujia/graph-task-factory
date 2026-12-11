"""Task packages: what is written reads back the same, and a package that is not sound is refused."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from graph_task_factory.utils import task_package
from graph_task_factory.utils.task_package import Check, PackageError, TableState, TaskPackage


def package(**changes: object) -> TaskPackage:
    fields: dict = {
        "id": "20261207-101502-001",
        "title": "Revenue by region",
        "question": "What is the total amount for each region?",
        "sql": "SELECT region, SUM(amount) FROM orders GROUP BY region",
        "dialect": "sqlite",
        "shape": "aggregate",
        "tables": (TableState(name="orders", rows=600, checksum="abc", signature="def"), TableState(name="a view")),
        "snapshot": "s-1234567",
        "facets": {
            "joins": 0,
            "value_ambiguity": 0,
            "code_spelling": False,
            "shape": "aggregate",
            "difficulty": "easy",
        },
        "columns": ("region", "total"),
        "rows": (("West", 10.5), ("East", 20.0), (None, 3.0)),
        "checks": (Check(name="sql_is_one_read_only_query", passed=True, detail="A single SELECT."),),
        "advisory": (Check(name="in_words", passed=True, detail="Totals per region.", data={"model": "m"}),),
        "attempts": ({"question": "q", "sql": "s", "error": "", "refused_by": "", "reason": ""},),
        "provenance": {"origin": "generated", "run": "20261207-101502", "author": "scripted m"},
        "outline": {"shape": "aggregate", "root": "orders"},
    }
    return TaskPackage(**(fields | changes))


def test_a_package_written_is_read_back_unchanged(tmp_path: Path) -> None:
    """Every field survives, including a missing value in the result and a table with no recorded state."""
    original = package()
    folder = task_package.write(tmp_path / "001-revenue", original)
    assert sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()) == sorted(task_package.FILES)
    assert task_package.read(folder) == original


def test_what_a_solver_is_given_holds_only_the_question(tmp_path: Path) -> None:
    """question.md is the question and nothing else; the SQL and the result are in their own folders."""
    folder = task_package.write(tmp_path / "p", package())
    assert (folder / "question.md").read_text() == "What is the total amount for each region?\n"
    assert "SELECT" not in (folder / "question.md").read_text()
    assert (folder / "solution" / "query.sql").read_text().startswith("SELECT region")
    task = (folder / "task.toml").read_text()
    assert 'rows = "as a collection, without regard to order"' in task and "SELECT" not in task


def test_a_package_is_not_written_over_another(tmp_path: Path) -> None:
    """A folder that exists is left alone."""
    task_package.write(tmp_path / "p", package())
    with pytest.raises(PackageError, match="already exists"):
        task_package.write(tmp_path / "p", package())


@pytest.mark.parametrize("missing", task_package.FILES)
def test_a_package_with_a_file_missing_is_refused(tmp_path: Path, missing: str) -> None:
    """Each of the six files is required."""
    folder = task_package.write(tmp_path / "p", package())
    (folder / missing).unlink()
    with pytest.raises(PackageError, match="is missing"):
        task_package.read(folder)


def test_an_expected_result_that_was_altered_is_refused(tmp_path: Path) -> None:
    """One changed value no longer matches the recorded hash."""
    folder = task_package.write(tmp_path / "p", package())
    path = folder / "expected" / "result.json"
    data = json.loads(path.read_text())
    data["rows"][0][1] = 999
    path.write_text(json.dumps(data))
    with pytest.raises(PackageError, match="does not match its recorded hash"):
        task_package.read(folder)


def test_a_package_whose_evidence_shows_a_failed_check_is_refused(tmp_path: Path) -> None:
    """Only accepted tasks are packaged: evidence with a failure, or with no checks, is not a package."""
    failed = package(checks=(Check(name="result_is_stable", passed=False, detail="Run 2 differed."),))
    with pytest.raises(PackageError, match="does not show every check passed .result_is_stable"):
        task_package.read(task_package.write(tmp_path / "a", failed))
    with pytest.raises(PackageError, match="no checks"):
        task_package.read(task_package.write(tmp_path / "b", package(checks=())))


def test_a_file_that_cannot_be_parsed_or_is_in_another_format_is_refused(tmp_path: Path) -> None:
    """Broken TOML, broken JSON, another format number, and a folder that is not there."""
    folder = task_package.write(tmp_path / "a", package())
    (folder / "task.toml").write_text("this is = = not toml")
    with pytest.raises(PackageError, match="cannot be read"):
        task_package.read(folder)
    folder = task_package.write(tmp_path / "b", package())
    (folder / "evidence.json").write_text("{not json")
    with pytest.raises(PackageError, match="cannot be read"):
        task_package.read(folder)
    folder = task_package.write(tmp_path / "c", package())
    task = folder / "task.toml"
    task.write_text(task.read_text().replace("format = 1", "format = 2"))
    with pytest.raises(PackageError, match="is format 2, not 1"):
        task_package.read(folder)
    with pytest.raises(PackageError, match="is not a folder"):
        task_package.read(tmp_path / "nowhere")


def test_the_result_hash_ignores_row_order_and_column_names_but_not_values() -> None:
    """The same rows in another order, under other names, hash the same; a changed value does not."""
    a = task_package.result_hash(("region", "total"), [("West", 10.5), ("East", 20.0)])
    assert a == task_package.result_hash(("x", "y"), [("East", 20.0), ("West", 10.5)])
    assert a != task_package.result_hash(("region", "total"), [("West", 10.5), ("East", 20.1)])
    assert a != task_package.result_hash(("region",), [("West", 10.5), ("East", 20.0)])


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Revenue by Region", "revenue-by-region"),
        ("  Top 5: 'W' option?! ", "top-5-w-option"),
        ("!!!", "task"),
        ("a" * 80, "a" * 50),
    ],
)
def test_a_title_becomes_a_safe_folder_name(title: str, expected: str) -> None:
    """Lower-case words and digits joined by hyphens; never empty, never long, never a path."""
    assert task_package.slug(title) == expected
    assert "/" not in task_package.slug("../../etc/passwd") and ".." not in task_package.slug("../../etc/passwd")
