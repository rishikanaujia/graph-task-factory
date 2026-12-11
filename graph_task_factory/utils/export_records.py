"""Tasks exported as benchmark-style records: one zip archive, made from packages (docs/product/R4.md).

    export.json     what this is, and what was left out
    tasks.jsonl     one record for each task
    results.jsonl   what each task's reference SQL returned; absent when results are left out
    schema.json     the tables the tasks read; absent when no graph was given
    README.md       what each file and field is

Three formats. They differ in field names and in how much a record carries,
never in what is true of a task: `records` is this product's own, `bird` and
`spider` use the field names of those benchmarks' records.

**What is left out is absent, never empty.** A record without reference SQL
has no field for it, so that nothing reads an empty string as a solution. An
export without results holds no hash of any result either: most results are
small, and a hash of a small result can be found by trying values.

**These are the benchmarks' record shapes, not their benchmarks.** No
database is shipped and the SQL is for the database it was validated on. The
README says so.

This module knows nothing about the engine or the platform: packages in,
files out, so that the command line and the application write the same export.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from typing import Any

from graph_task_factory.utils import task_package
from graph_task_factory.utils.task_package import NOT_MEASURED, TaskPackage

FORMAT_VERSION = 1
RECORDS, BIRD, SPIDER = "records", "bird", "spider"
FORMATS = (RECORDS, BIRD, SPIDER)
# What each format is for, in a line, where a page and the README both read it.
FORMAT_ABOUT = {
    RECORDS: "Everything that can be said of a task in a line, in this product's own field names.",
    BIRD: "The field names of BIRD's records: question_id, db_id, question, evidence, SQL, difficulty.",
    SPIDER: "The field names of Spider's records: db_id, question, query.",
}
# The field that names a task in each format's records, and in results.jsonl beside it.
ID_FIELD = {RECORDS: "id", BIRD: "question_id", SPIDER: "index"}
# The field that holds the reference SQL in each format.
SQL_FIELD = {RECORDS: "sql", BIRD: "SQL", SPIDER: "query"}

MAX_DB_ID = 64
_DB_ID = re.compile(r"[A-Za-z0-9_-]+")
SOLVER_AGREEMENT = "solvers_agree"

NOT_BENCHMARKS = (
    "These records use the field names of common text-to-SQL benchmarks; they are not those benchmarks. "
    "No database is shipped with them, and the SQL is written for the database it was validated on, so a "
    "benchmark's own scoring scripts, which run SQL on a database file of their own, cannot score these as they are."
)


class ExportError(Exception):
    """An export that cannot be made, with why, for the person who asked."""


@dataclass(frozen=True)
class Choices:
    """What an export is to hold."""

    format: str = RECORDS
    sql: bool = True
    results: bool = True
    # One name for the whole export, in every record. It need not be the database's own.
    db_id: str = "database"

    def __post_init__(self) -> None:
        if self.format not in FORMATS:
            raise ExportError(f"{self.format!r} is not a format. The formats are {', '.join(FORMATS)}.")
        check_db_id(self.db_id)

    @property
    def left_out(self) -> list[str]:
        """What was left out, in words, in the order the files would have held it."""
        return [said for said, held in (("reference SQL", self.sql), ("expected results", self.results)) if not held]

    @property
    def suffix(self) -> str:
        """The end of the archive's name: the format, and what was left out."""
        return self.format + ("" if self.sql else "-no-sql") + ("" if self.results else "-no-results")


def check_db_id(text: str) -> str:
    """A name for the database in an export: letters, digits, hyphens and underscores. Raises `ExportError`."""
    if not text or len(text) > MAX_DB_ID or _DB_ID.fullmatch(text) is None:
        raise ExportError(
            f"A database name in an export is letters, digits, hyphens and underscores, at most {MAX_DB_ID}."
        )
    return text


def db_id_from(name: str) -> str:
    """A database's own name made into one an export can carry.

    A database that is a file is named by its path: only the file's own name
    is taken, without its ending, so that no folder of the machine it was on
    leaves with the export. What is not allowed becomes an underscore.
    """
    last = re.split(r"[/\\]", name.strip())[-1]
    stem = last.rsplit(".", 1)[0] if "." in last.strip(".") else last
    made = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")[:MAX_DB_ID]
    return made or "database"


@dataclass(frozen=True)
class Item:
    """One task to export: its package, the name it goes by in `records`, and its revision where it has one."""

    package: TaskPackage
    id: str
    revision: int | None = None


def solver_agreement(package: TaskPackage) -> str | None:
    """How many solver runs returned the reference result, as "3 of 3"; None where the package does not say."""
    check = next((c for c in package.checks if c.name == SOLVER_AGREEMENT), None)
    if check is None:
        return None
    matched, runs = check.data.get("matched"), check.data.get("runs")
    if not isinstance(matched, int) or not isinstance(runs, list) or not runs:
        return None
    return f"{matched} of {len(runs)}"


def difficulty(package: TaskPackage) -> str:
    """The task's difficulty in this product's own words; "not measured" for a task edited beyond its outline."""
    return str(package.facets.get("difficulty") or NOT_MEASURED)


def record(item: Item, place: int, choices: Choices) -> dict[str, Any]:
    """One task as a record of the chosen format. `place` is its place in the export, from 1.

    The fields are in a fixed order. Reference SQL that is left out is absent.
    """
    package = item.package
    sql = {SQL_FIELD[choices.format]: package.sql} if choices.sql else {}
    if choices.format == SPIDER:
        return {"db_id": choices.db_id, "question": package.question, **sql}
    if choices.format == BIRD:
        # `evidence` is BIRD's word for a hint given to the solver. No hint is given here, and the checks
        # a task passed are not one: the field is there because tools expect it, and it is always empty.
        fields = {"question_id": place - 1, "db_id": choices.db_id, "question": package.question, "evidence": ""}
        return {**fields, **sql, "difficulty": difficulty(package)}
    return {
        "id": item.id,
        "db_id": choices.db_id,
        "question": package.question,
        **sql,
        "dialect": package.dialect,
        "difficulty": difficulty(package),
        "shape": package.shape,
        "tables": [t.name for t in package.tables],
        "revision": item.revision,
        "snapshot": package.snapshot,
        "checks_passed": len(package.checks),
        "solver_agreement": solver_agreement(package),
    }


def result_line(item: Item, place: int, choices: Choices) -> dict[str, Any]:
    """What a task's reference SQL returned, named as its record is named."""
    name = ID_FIELD[choices.format]
    named = item.id if choices.format == RECORDS else place - 1
    package = item.package
    return {name: named, "columns": list(package.columns), "rows": [list(row) for row in package.rows]}


def _lines(rows: list[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in rows).encode()


def manifest(items: list[Item], choices: Choices, source: dict[str, Any], made_at: str, files: list[str]) -> dict:
    """`export.json`: what the archive is, where it came from, and what was left out."""
    dialects = sorted({item.package.dialect for item in items})
    return {
        "export_format": FORMAT_VERSION,
        "format": choices.format,
        "about_the_format": FORMAT_ABOUT[choices.format],
        "db_id": choices.db_id,
        "tasks": len(items),
        "dialect": dialects[0] if len(dialects) == 1 else dialects,
        "left_out": choices.left_out,
        "files": files,
        "task_named_by": ID_FIELD[choices.format],
        "results_compared": task_package.COMPARE if choices.results else None,
        "made_at": made_at,
        "source": source,
        "note": NOT_BENCHMARKS,
    }


_FIELDS = {
    RECORDS: [
        ("id", "the task and its revision"),
        ("db_id", "one name for the database, the same in every record"),
        ("question", "what a solver is given"),
        ("sql", "the reference SQL, as it was validated"),
        ("dialect", "the kind of database the SQL is written for"),
        ("difficulty", "easy, medium or hard, by this product's own measure; or not measured"),
        ("shape", "filter, join, aggregate or ranking; or not measured"),
        ("tables", "the tables the reference SQL reads"),
        ("revision", "which revision of the task this is; null where it has none"),
        ("snapshot", "the snapshot of the database's graph the task was validated on"),
        ("checks_passed", "how many checks the task passed; every one that ran"),
        ("solver_agreement", "how many solver runs, given only the question, returned the reference result"),
    ],
    BIRD: [
        ("question_id", "the task's place in this file, from 0"),
        ("db_id", "one name for the database, the same in every record"),
        ("question", "what a solver is given"),
        ("evidence", "always empty: no hint is given to a solver here"),
        ("SQL", "the reference SQL, as it was validated"),
        ("difficulty", "easy, medium or hard, by this product's own measure; not BIRD's scale"),
    ],
    SPIDER: [
        ("db_id", "one name for the database, the same in every record"),
        ("question", "what a solver is given"),
        ("query", "the reference SQL, as it was validated"),
    ],
}


def readme(found: dict[str, Any]) -> str:
    """`README.md`: what was left out first, then each file and field. Made from `export.json` alone."""
    choices_sql = "reference SQL" not in found["left_out"]
    lines = ["# Exported tasks", ""]
    if found["left_out"]:
        lines += [f"**Left out of this export: {' and '.join(found['left_out'])}.**", ""]
    else:
        lines += ["This export holds each task's reference SQL and expected result.", ""]
    dialect = found["dialect"] if isinstance(found["dialect"], str) else ", ".join(found["dialect"])
    lines += [
        f"{found['tasks']} task{'s' if found['tasks'] != 1 else ''}, in the `{found['format']}` format. "
        f"The SQL is written for {dialect}.",
        "",
        found["note"],
        "",
        "Every task here passed checks decided by running queries, and was approved by a person where the "
        "export is of a frozen version. That is evidence that a question can be answered and read one way. "
        "It is not proof that the SQL is right.",
        "",
        "## Files",
        "",
        "- `export.json`: what this export is, where it came from, and what was left out.",
        "- `tasks.jsonl`: one task on each line, as JSON.",
    ]
    if "results.jsonl" in found["files"]:
        lines.append(
            f"- `results.jsonl`: for each task, by its `{found['task_named_by']}`, the columns and rows its "
            "reference SQL returned when it was validated. Rows are compared as a collection without regard to "
            "order; column names are ignored; numbers are rounded to 6 decimal places."
        )
    if "schema.json" in found["files"]:
        lines.append(
            "- `schema.json`: the tables the tasks read, with their columns, types and keys, and the joins "
            "among them that were trusted. It holds no value from the database."
        )
    lines += ["", "## Fields of a record", ""]
    for name, about in _FIELDS[found["format"]]:
        if name == SQL_FIELD[found["format"]] and not choices_sql:
            continue
        lines.append(f"- `{name}`: {about}.")
    if found["format"] == SPIDER:
        lines += [
            "",
            "Spider's own records also hold each query in parsed forms (`sql`, `query_toks` and others). "
            "Those are not here. A task is named by its place in the file, from 0.",
        ]
    return "\n".join(lines) + "\n"


def files(
    items: list[Item], choices: Choices, source: dict[str, Any], made_at: str, schema: dict[str, Any] | None = None
) -> dict[str, bytes]:
    """The export's files, by name. `source` says what was exported; `schema` is the tables, when there is a graph."""
    if not items:
        raise ExportError("There is no task to export.")
    held: dict[str, bytes] = {
        "tasks.jsonl": _lines([record(item, place, choices) for place, item in enumerate(items, 1)])
    }
    if choices.results:
        held["results.jsonl"] = _lines([result_line(item, place, choices) for place, item in enumerate(items, 1)])
    if schema is not None:
        held["schema.json"] = (json.dumps(schema, indent=1, ensure_ascii=False) + "\n").encode()
    names = ["export.json", *held, "README.md"]
    found = manifest(items, choices, source, made_at, names)
    return {
        "export.json": (json.dumps(found, indent=1, ensure_ascii=False, default=str) + "\n").encode(),
        **held,
        "README.md": readme(found).encode(),
    }


def archive(held: dict[str, bytes]) -> bytes:
    """The files as one zip archive."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as made:
        for name, content in held.items():
            made.writestr(name, content)
    return out.getvalue()
