"""An export's description of the tables, from the graph, and the export command on a run's packages."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from graph_task_factory.engine import cli
from graph_task_factory.engine.export import schema_of
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm import ScriptedLLM
from graph_task_factory.engine.stages.outline import Outline
from graph_task_factory.engine.tests.test_pipeline import intent, outlines, solver_for, sql_for, written  # noqa: F401
from graph_task_factory.utils import task_package


def test_the_schema_names_tables_columns_and_trusted_joins_and_holds_no_stored_value(
    sales_paths: tuple[Path, Path],
) -> None:
    """Three joined tables: their columns with types, the joins the graph trusts among them, and nothing a
    row holds. A table the graph does not hold is listed as such."""
    with GraphStore.open(sales_paths[1]) as store:
        found = schema_of(store, ["orders", "customers", "regions", "orders", "nowhere"])
    assert [t["name"] for t in found["tables"]] == ["orders", "customers", "regions", "nowhere"]
    assert found["tables"][3] == {"name": "nowhere", "in_graph": False, "columns": []}
    orders = found["tables"][0]
    assert [c["name"] for c in orders["columns"]][:3] == ["order_ref", "customer_ref", "status"]
    assert {"name": "amount", "type": "number", "native_type": "REAL", "nullable": True} in orders["columns"]
    joined = {(j["from_table"], j["to_table"]) for j in found["joins"]}
    assert joined == {("orders", "customers"), ("customers", "regions")}
    assert found["holds_values"] is False
    said = json.dumps(found)
    for stored in ("DELIVERED", "Customer Name", "North", "ENT", "example.com"):
        assert stored not in said


def test_a_marked_column_is_named_with_its_mark_or_left_out_where_names_are_kept(
    sales_paths: tuple[Path, Path],
) -> None:
    """`email` is personal data: listed with that mark and nothing more; with names kept from models, not
    listed at all, and no join through such a column is described."""
    with GraphStore.open(sales_paths[1]) as store:
        shown = schema_of(store, ["customers"])
        kept = schema_of(store, ["customers"], hide_personal_names=True)
    email = next(c for c in shown["tables"][0]["columns"] if c["name"] == "email")
    assert email["marked"] == "personal data"
    assert all("marked" not in c for c in shown["tables"][0]["columns"] if c["name"] != "email")
    assert "email" not in [c["name"] for c in kept["tables"][0]["columns"]]
    assert shown["joins"] == [], "a join to a table that was not asked for is not described"


@pytest.fixture
def run_folder(
    sales_paths: tuple[Path, Path],
    outlines: list[Outline],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """A run's folder with two accepted tasks, written by the run command with scripted models."""
    db, store = sales_paths
    monkeypatch.chdir(tmp_path)
    clients = iter(
        [
            ScriptedLLM([intent("One"), intent("Two")]),
            ScriptedLLM([written(outlines[0]), written(outlines[1])]),
            solver_for(outlines),
            None,
        ]
    )
    monkeypatch.setattr(cli, "client_for", lambda chosen, settings: next(clients))
    out = tmp_path / "run"
    run = [
        "run",
        "--type",
        "sqlite",
        "--database",
        str(db),
        "--store",
        str(store),
        "--count",
        "2",
        "--max-filters",
        "1",
        "--out",
        str(out),
    ]
    assert cli.main(run) == cli.EXIT_OK
    return out


def lines(archive: Path, name: str) -> list[dict]:
    with zipfile.ZipFile(archive) as made:
        return [json.loads(line) for line in made.read(name).decode().splitlines()]


@pytest.mark.parametrize("chosen", ["records", "bird", "spider"])
def test_the_export_command_writes_a_runs_packages_in_each_format(
    run_folder: Path, sales_paths: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], chosen: str
) -> None:
    """Each package is a record with its question and SQL, its result beside it, and the tables described."""
    out = tmp_path / f"{chosen}.zip"
    asked = ["export", str(run_folder), "--out", str(out), "--format", chosen, "--store", str(sales_paths[1])]
    assert cli.main(asked) == cli.EXIT_OK
    assert f"Wrote 2 tasks to {out} in the {chosen} format." in capsys.readouterr().out
    packages = [task_package.read(p) for p in sorted((run_folder / "tasks").iterdir())]
    held = lines(out, "tasks.jsonl")
    field = {"records": "sql", "bird": "SQL", "spider": "query"}[chosen]
    assert [(line["question"], line[field]) for line in held] == [(p.question, p.sql) for p in packages]
    assert {line["db_id"] for line in held} == {"sales"}
    results = lines(out, "results.jsonl")
    assert [r["rows"] for r in results] == [[list(row) for row in p.rows] for p in packages]
    with zipfile.ZipFile(out) as made:
        assert made.namelist() == ["export.json", "tasks.jsonl", "results.jsonl", "schema.json", "README.md"]
        found = json.loads(made.read("export.json"))
        schema = json.loads(made.read("schema.json"))
    assert (found["format"], found["tasks"], found["dialect"], found["left_out"]) == (chosen, 2, "sqlite", [])
    assert found["source"]["kind"] == "packages"
    assert {t["name"] for t in schema["tables"]} == {t.name for p in packages for t in p.tables}


def test_the_export_command_leaves_out_what_it_is_told_to_and_says_what_it_did(
    run_folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No SQL, no results, another name for the database, and no graph: the archive holds questions only."""
    out = tmp_path / "questions.zip"
    asked = ["export", str(run_folder), "--out", str(out), "--without-sql", "--without-results", "--db-id", "shop_a"]
    assert cli.main(asked) == cli.EXIT_OK
    printed = capsys.readouterr().out
    assert "Left out: reference SQL and expected results." in printed
    assert "does not describe the tables" in printed
    with zipfile.ZipFile(out) as made:
        assert made.namelist() == ["export.json", "tasks.jsonl", "README.md"]
    held = lines(out, "tasks.jsonl")
    assert all("sql" not in line and line["db_id"] == "shop_a" for line in held)


def test_the_export_command_refuses_a_file_that_exists_a_name_that_is_not_one_and_a_folder_with_no_packages(
    run_folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is overwritten, and each refusal says why."""
    out = tmp_path / "there.zip"
    out.write_text("kept")
    assert cli.main(["export", str(run_folder), "--out", str(out)]) == cli.EXIT_USAGE
    assert out.read_text() == "kept" and "already exists" in capsys.readouterr().err
    fresh = tmp_path / "new.zip"
    assert cli.main(["export", str(run_folder), "--out", str(fresh), "--db-id", "not a name"]) == cli.EXIT_USAGE
    assert "letters, digits, hyphens and underscores" in capsys.readouterr().err and not fresh.exists()
    assert cli.main(["export", str(tmp_path / "empty"), "--out", str(fresh)]) == cli.EXIT_FAILED
    assert "holds no task packages" in capsys.readouterr().err and not fresh.exists()
