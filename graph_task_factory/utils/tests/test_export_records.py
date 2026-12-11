"""Tasks exported as records: each format's fields, what is left out, and what the export says of itself."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest

from graph_task_factory.utils import export_records as records
from graph_task_factory.utils.export_records import Choices, ExportError, Item
from graph_task_factory.utils.task_package import NOT_MEASURED, Check, TableState, TaskPackage

MADE = "2026-12-09T12:00:00+00:00"
SOURCE = {"kind": "version", "set": "Baseline", "version": 2, "fingerprint": "f" * 64}


def package(**changed: Any) -> TaskPackage:
    agreed = {"matched": 2, "required": 2, "runs": [{"run": 1}, {"run": 2}, {"run": 3}]}
    fields: dict[str, Any] = {
        "id": "run-001",
        "title": "Web orders by store",
        "question": "Which stores took web orders?",
        "sql": "SELECT s.name FROM orders o JOIN stores s ON o.store_id = s.store_id WHERE o.channel = 'Web'",
        "dialect": "postgresql",
        "shape": "join",
        "tables": (TableState(name="orders", rows=100), TableState(name="stores", rows=12)),
        "snapshot": "s-1",
        "facets": {"joins": 1, "difficulty": "medium"},
        "columns": ("name",),
        "rows": (("High Street",), ("Dubai Mall",)),
        "checks": (
            Check(name="sql_is_one_read_only_query", passed=True, detail="A single SELECT."),
            Check(name="solvers_agree", passed=True, detail="2 of 3.", data=agreed),
        ),
        "outline": {"root": "orders"},
    }
    return TaskPackage(**(fields | changed))


EDITED = package(
    id="k-2-edit-e",
    question="How many suppliers are in the United Kingdom?",
    sql="SELECT COUNT(*) FROM suppliers WHERE country = 'United Kingdom'",
    shape=NOT_MEASURED,
    facets={"difficulty": NOT_MEASURED},
    tables=(TableState(name="suppliers"),),
    columns=("count",),
    rows=((5,),),
    outline=None,
)
ITEMS = [Item(package(), "k-1-r1", 1), Item(EDITED, "k-2-r3", 3)]


def read(held: dict[str, bytes], name: str) -> list[dict]:
    return [json.loads(line) for line in held[name].decode().splitlines()]


def test_the_records_format_says_everything_of_a_task_in_a_line_with_its_fields_in_order() -> None:
    """A generated task and one edited beyond its outline: the same fields, in the same order, for both."""
    held = records.files(ITEMS, Choices(db_id="shop"), SOURCE, MADE)
    first, second = read(held, "tasks.jsonl")
    wanted = ["id", "db_id", "question", "sql", "dialect", "difficulty", "shape", "tables", "revision", "snapshot"]
    assert list(first) == list(second) == [*wanted, "checks_passed", "solver_agreement"]
    assert first == {
        "id": "k-1-r1",
        "db_id": "shop",
        "question": "Which stores took web orders?",
        "sql": ITEMS[0].package.sql,
        "dialect": "postgresql",
        "difficulty": "medium",
        "shape": "join",
        "tables": ["orders", "stores"],
        "revision": 1,
        "snapshot": "s-1",
        "checks_passed": 2,
        "solver_agreement": "2 of 3",
    }
    assert (second["difficulty"], second["shape"], second["revision"]) == (NOT_MEASURED, NOT_MEASURED, 3)
    assert read(held, "results.jsonl") == [
        {"id": "k-1-r1", "columns": ["name"], "rows": [["High Street"], ["Dubai Mall"]]},
        {"id": "k-2-r3", "columns": ["count"], "rows": [[5]]},
    ]
    assert list(held) == ["export.json", "tasks.jsonl", "results.jsonl", "README.md"]


def test_the_bird_and_spider_formats_use_those_benchmarks_field_names_and_nothing_is_put_under_evidence() -> None:
    """BIRD's six fields with an empty hint and this product's own difficulty; Spider's three. Results are
    named by the task's place, from 0."""
    bird = records.files(ITEMS, Choices(records.BIRD, db_id="shop"), SOURCE, MADE)
    first, second = read(bird, "tasks.jsonl")
    assert list(first) == ["question_id", "db_id", "question", "evidence", "SQL", "difficulty"]
    assert (first["question_id"], second["question_id"], first["evidence"], first["difficulty"]) == (0, 1, "", "medium")
    assert first["SQL"] == ITEMS[0].package.sql and second["difficulty"] == NOT_MEASURED
    assert [line["question_id"] for line in read(bird, "results.jsonl")] == [0, 1]

    spider = records.files(ITEMS, Choices(records.SPIDER, db_id="shop"), SOURCE, MADE)
    assert read(spider, "tasks.jsonl")[0] == {
        "db_id": "shop",
        "question": "Which stores took web orders?",
        "query": ITEMS[0].package.sql,
    }
    assert [line["index"] for line in read(spider, "results.jsonl")] == [0, 1]
    assert "parsed forms" in spider["README.md"].decode()


@pytest.mark.parametrize("chosen", records.FORMATS)
def test_reference_sql_left_out_is_absent_from_every_record_and_the_export_says_so(chosen: str) -> None:
    """No field for the SQL at all, in any format; the description and the README's first lines say it was
    left out; the results are still there."""
    choices = Choices(chosen, sql=False, db_id="shop")
    held = records.files(ITEMS, choices, SOURCE, MADE)
    for line in read(held, "tasks.jsonl"):
        assert not {"sql", "SQL", "query"} & set(line)
        assert "SELECT" not in json.dumps(line)
    found = json.loads(held["export.json"])
    assert found["left_out"] == ["reference SQL"] and "results.jsonl" in found["files"]
    readme = held["README.md"].decode()
    assert readme.splitlines()[2] == "**Left out of this export: reference SQL.**"
    assert "the reference SQL, as it was validated" not in readme
    assert choices.suffix == f"{chosen}-no-sql"


def test_an_export_without_results_holds_no_result_no_row_and_no_hash_of_one() -> None:
    """The results file is not there, nothing is named for a hash or a fingerprint of a result, and no value a
    result held is anywhere in the archive unless a question names it."""
    choices = Choices(sql=False, results=False, db_id="shop")
    held = records.files(ITEMS, choices, SOURCE, MADE)
    assert list(held) == ["export.json", "tasks.jsonl", "README.md"]
    everything = b"".join(held.values()).decode()
    assert "High Street" not in everything and "Dubai Mall" not in everything
    found = json.loads(held["export.json"])
    assert found["left_out"] == ["reference SQL", "expected results"] and found["results_compared"] is None
    for line in read(held, "tasks.jsonl"):
        assert not any("hash" in name or "fingerprint" in name or "sha256" in name for name in line)
    # The version's own fingerprint is of the whole version and stays.
    assert found["source"]["fingerprint"] == "f" * 64
    assert "**Left out of this export: reference SQL and expected results.**" in held["README.md"].decode()
    assert choices.suffix == "records-no-sql-no-results"


def test_the_export_describes_itself_and_says_it_is_not_a_benchmark() -> None:
    """Where it came from, the format, how many tasks, the dialect, how results are compared, and the note."""
    held = records.files(ITEMS, Choices(records.BIRD, db_id="retail_dw"), SOURCE, MADE, schema={"tables": []})
    found = json.loads(held["export.json"])
    assert (found["export_format"], found["format"], found["db_id"], found["tasks"], found["dialect"]) == (
        1,
        "bird",
        "retail_dw",
        2,
        "postgresql",
    )
    assert (found["task_named_by"], found["made_at"], found["source"]) == ("question_id", MADE, SOURCE)
    assert found["files"] == ["export.json", "tasks.jsonl", "results.jsonl", "schema.json", "README.md"]
    assert found["results_compared"]["rows"].startswith("as a collection")
    assert "they are not those benchmarks" in found["note"] and found["left_out"] == []
    readme = held["README.md"].decode()
    assert found["note"] in readme and "It is not proof that the SQL is right." in readme
    assert "holds no value from the database" in readme and "not BIRD's scale" in readme
    assert json.loads(held["schema.json"]) == {"tables": []}


def test_a_database_name_in_an_export_is_a_plain_word_and_one_is_made_from_the_databases_own() -> None:
    """Letters, digits, hyphens and underscores, at most 64; anything else is refused, as is a format that is
    not one and an export of nothing."""
    assert records.check_db_id("retail-dw_2") == "retail-dw_2"
    for wrong in ("", "has space", "../etc", "a" * 65, "naïve", "x\ny"):
        with pytest.raises(ExportError, match="letters, digits, hyphens and underscores"):
            Choices(db_id=wrong)
    assert records.db_id_from("Retail DW (prod)") == "Retail_DW_prod"
    assert records.db_id_from("") == "database" and records.db_id_from("../../x") == "x"
    # A database that is a file: its own name and no folder of the machine it was on.
    assert records.db_id_from("/Users/someone/data/sales.sqlite") == "sales"
    assert records.db_id_from("C:\\data\\retail.v2.db") == "retail_v2"
    with pytest.raises(ExportError, match="not a format"):
        Choices("csv")
    with pytest.raises(ExportError, match="no task to export"):
        records.files([], Choices(), SOURCE, MADE)


def test_what_a_package_does_not_say_is_null_and_text_is_written_as_it_is() -> None:
    """A package with no solver agreement data has none claimed; a question in another script is not escaped."""
    plain = package(
        checks=(Check(name="sql_runs", passed=True, detail="It ran."),), question="Quelles régions à l'été ?"
    )
    held = records.files([Item(plain, "p-1")], Choices(db_id="shop"), {"kind": "packages"}, MADE)
    (line,) = read(held, "tasks.jsonl")
    assert (line["solver_agreement"], line["revision"], line["checks_passed"]) == (None, None, 1)
    assert "Quelles régions à l'été ?" in held["tasks.jsonl"].decode()


def test_the_files_are_one_zip_archive_in_their_order() -> None:
    """The archive holds exactly the files, readable back."""
    held = records.files(ITEMS, Choices(db_id="shop"), SOURCE, MADE)
    with zipfile.ZipFile(io.BytesIO(records.archive(held))) as made:
        assert made.namelist() == list(held)
        assert made.read("tasks.jsonl") == held["tasks.jsonl"]
