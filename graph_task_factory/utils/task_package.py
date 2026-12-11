"""A task package: one accepted task as a folder, and the one way to read or write one.

    001-<short-title>/
    ├── question.md        what a solver is given
    ├── task.toml          identity, tables, snapshot, facets, comparison rule, provenance
    ├── solution/query.sql the reference SQL
    ├── expected/result.json    the rows the reference SQL returned
    ├── expected/result.sha256  a hash of those rows
    └── evidence.json      every check, every attempt, every solver run

A package is checked whenever it is read (`read`), so that everything that uses
one, the command line now and the application later, sees the same package or
refuses it for the same reason. A package that is missing a file, cannot be
parsed, or whose expected result does not match its hash is refused.

A solver is given `question.md` and nothing from `solution/` or `expected/`.
A package holds customer data: the question and the result contain values from
the database it was made from.

This module knows nothing about the engine: it takes and returns plain data, so
that the platform can read packages without importing the engine.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Any

import tomli_w
from pydantic import BaseModel, ConfigDict, Field, ValidationError

FORMAT = 1
FILES = (
    "question.md",
    "task.toml",
    "solution/query.sql",
    "expected/result.json",
    "expected/result.sha256",
    "evidence.json",
)
# How results are compared, written into every package so that it can be read
# without the code that made it.
COMPARE = {
    "rows": "as a collection, without regard to order",
    "columns": "matched in order; names are ignored",
    "numbers": "rounded to 6 decimal places",
    "text": "exact",
}


# The shape and the difficulty of a task a person edited beyond its outline: nobody measured what they wrote.
NOT_MEASURED = "not measured"


class PackageError(Exception):
    """A folder is not a usable task package. The message says why."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Check(_Model):
    name: str
    passed: bool
    detail: str
    data: dict[str, Any] = {}


class TableState(_Model):
    """One table the task reads, as it was when the task was validated."""

    name: str
    rows: int | None = None
    checksum: str | None = None
    signature: str | None = None


class TaskPackage(_Model):
    id: str
    title: str
    question: str = Field(min_length=1)
    sql: str = Field(min_length=1)
    # The database type the SQL is written for.
    dialect: str
    shape: str
    # Tables the reference SQL reads, and their state when the task was validated.
    tables: tuple[TableState, ...]
    snapshot: str
    facets: dict[str, Any]
    columns: tuple[str, ...]
    # Rows in the form results are compared in: numbers rounded, dates as text.
    rows: tuple[tuple[Any, ...], ...]
    checks: tuple[Check, ...]
    advisory: tuple[Check, ...] = ()
    # Every draft the author wrote, with the check that refused each but the last.
    attempts: tuple[dict[str, Any], ...] = ()
    # Where the task came from: generated or edited, which run, which models.
    provenance: dict[str, Any] = {}
    # The outline it was drawn from, so the checks can be run again. None for an edited task.
    outline: dict[str, Any] | None = None


def slug(title: str, limit: int = 50) -> str:
    """A title as part of a folder name: lower-case words joined by hyphens."""
    words = re.findall(r"[a-z0-9]+", title.lower())
    text = "-".join(words)[:limit].strip("-")
    return text or "task"


def result_hash(columns: tuple[str, ...] | list[str], rows: Any) -> str:
    """A hash of a result in its compared form: the rows sorted, the column count, no column names."""
    canonical = sorted(json.dumps(list(row), sort_keys=True, default=str) for row in rows)
    text = json.dumps({"columns": len(columns), "rows": canonical})
    return hashlib.sha256(text.encode()).hexdigest()


def content_hash(package: TaskPackage) -> str:
    """A hash of what a task is: its question, its reference SQL and its expected result.

    What a frozen version records of each task, so that a package whose
    question or SQL was altered afterwards is found, as one whose result was
    altered already is. The evidence and the identity in `task.toml` are not in
    it: they say how the task was made, not what it asks or what answers it.
    """
    parts = (package.question.strip(), package.sql.strip(), result_hash(package.columns, package.rows))
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def write(folder: Path, package: TaskPackage) -> Path:
    """Write a package to `folder`, which must not exist. Returns the folder."""
    if folder.exists():
        raise PackageError(f"{folder} already exists")
    (folder / "solution").mkdir(parents=True)
    (folder / "expected").mkdir()
    (folder / "question.md").write_text(package.question.strip() + "\n")
    (folder / "solution" / "query.sql").write_text(package.sql.strip() + "\n")
    task = {
        "format": FORMAT,
        "id": package.id,
        "title": package.title,
        "shape": package.shape,
        "dialect": package.dialect,
        "snapshot": package.snapshot,
        "tables": [{k: v for k, v in t.model_dump().items() if v is not None} for t in package.tables],
        "facets": package.facets,
        "compare": COMPARE,
        "provenance": {k: v for k, v in package.provenance.items() if v is not None},
    }
    (folder / "task.toml").write_text(tomli_w.dumps(task))
    result = {"columns": list(package.columns), "rows": [list(r) for r in package.rows]}
    (folder / "expected" / "result.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    (folder / "expected" / "result.sha256").write_text(result_hash(package.columns, package.rows) + "\n")
    evidence = {
        "checks": [c.model_dump() for c in package.checks],
        "advisory": [c.model_dump() for c in package.advisory],
        "attempts": list(package.attempts),
        "outline": package.outline,
    }
    (folder / "evidence.json").write_text(json.dumps(evidence, indent=1, default=str) + "\n")
    return folder


def read(folder: Path) -> TaskPackage:
    """Read a package, checking it first. Raises `PackageError` saying what is wrong."""
    if not folder.is_dir():
        raise PackageError(f"{folder} is not a folder")
    missing = [name for name in FILES if not (folder / name).is_file()]
    if missing:
        raise PackageError(f"{folder.name} is missing {', '.join(missing)}")
    try:
        task = tomllib.loads((folder / "task.toml").read_text())
        result = json.loads((folder / "expected" / "result.json").read_text())
        evidence = json.loads((folder / "evidence.json").read_text())
    except (tomllib.TOMLDecodeError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise PackageError(f"{folder.name} has a file that cannot be read: {e}") from e
    if task.get("format") != FORMAT:
        raise PackageError(f"{folder.name} is format {task.get('format')!r}, not {FORMAT}")
    try:
        package = TaskPackage(
            id=task["id"],
            title=task["title"],
            question=(folder / "question.md").read_text().strip(),
            sql=(folder / "solution" / "query.sql").read_text().strip(),
            dialect=task["dialect"],
            shape=task["shape"],
            tables=tuple(TableState(**t) for t in task["tables"]),
            snapshot=task["snapshot"],
            facets=task.get("facets", {}),
            columns=tuple(result["columns"]),
            rows=tuple(tuple(r) for r in result["rows"]),
            checks=tuple(Check(**c) for c in evidence["checks"]),
            advisory=tuple(Check(**c) for c in evidence.get("advisory", [])),
            attempts=tuple(evidence.get("attempts", [])),
            provenance=task.get("provenance", {}),
            outline=evidence.get("outline"),
        )
    except (KeyError, TypeError, ValidationError) as e:
        raise PackageError(f"{folder.name} is not in the expected form: {str(e).splitlines()[0][:200]}") from e
    recorded = (folder / "expected" / "result.sha256").read_text().strip()
    if recorded != result_hash(package.columns, package.rows):
        raise PackageError(f"{folder.name}: the expected result does not match its recorded hash")
    failed = [c.name for c in package.checks if not c.passed]
    if failed or not package.checks:
        # Only accepted tasks are packaged. One that says otherwise was altered or made wrongly.
        raise PackageError(
            f"{folder.name}: its evidence does not show every check passed ({', '.join(failed) or 'no checks'})"
        )
    return package
