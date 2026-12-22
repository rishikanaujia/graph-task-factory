"""What the reader and the API exchange about a task's package and the graph it was made from (docs/platform/P6.md).

The reader opens a package, through `utils/task_package.py`, and answers with
`PackageView`: everything a task's page shows. The API checks the answer
against these shapes before passing any of it on.

Two things are left out on purpose. A check's own data, which can hold rows
from the customer's database, is not carried, but for what each solver run
wrote and how it ended. And a result is carried only up to the number of rows
asked for, with how many there are in all: the whole result is in the download.

A package holds customer data, and so does this: the question, the SQL and the
rows carry values from the database.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from graph_task_factory.utils.graph_view import JoinView
from graph_task_factory.utils.task_package import TaskPackage, result_hash

# The name of the check whose data lists the solver runs. The engine's own name for it.
SOLVERS_AGREE = "solvers_agree"
_RUN_FIELDS = ("run", "provider", "model", "sql", "outcome")


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Lenient(BaseModel):
    """Read from a package's own data, which may carry more than a page needs."""

    model_config = ConfigDict(extra="ignore")


class TableStateView(_View):
    """A table as it was recorded: when a task was validated, or at a graph's build."""

    name: str
    rows: int | None = None
    checksum: str | None = None
    # A hash of its columns.
    signature: str | None = None


class CheckView(_View):
    name: str
    passed: bool
    detail: str


class SolverRunView(_View):
    """One solver run of the last check: the SQL it wrote from the question alone, and how that ended."""

    run: int | None = None
    provider: str = ""
    model: str = ""
    sql: str | None = None
    outcome: str = ""


class AttemptView(_View):
    """One draft the author wrote. All but the last were refused, by the check named."""

    question: str | None = None
    sql: str | None = None
    error: str = ""
    refused_by: str = ""
    reason: str = ""


class OutlineJoinView(_Lenient):
    from_table: str
    from_column: str
    to_table: str
    to_column: str


class OutlineFilterView(_Lenient):
    table: str
    column: str
    # The value exactly as stored.
    value: str
    rows: int | None = None
    # equals, one_of, not or flag (docs/product/R17.md); a package written before there were kinds is equals.
    kind: str = "equals"
    # one_of: the list's other values. flag: the column's other value.
    others: list[str] = []
    # A code read through its lookup: "code" (the filter is on the code; `means` is its meaning) or "meaning" (the
    # filter is on the lookup's description; `means` is the code). "" for neither, as before lookups.
    lookup: str = ""
    means: str = ""


class OutlineReturnView(_Lenient):
    # Columns listed or grouped by, as (table, column).
    columns: list[tuple[str, str]] = []
    # For a count or a total: "count", or "sum" / "avg" of `measure`.
    function: str | None = None
    measure: tuple[str, str] | None = None
    # For a ranking: how many groups are kept.
    limit: int | None = None


class OutlineView(_Lenient):
    """The part of the graph a task was drawn from."""

    root: str
    tables: list[str] = []
    joins: list[OutlineJoinView] = []
    filters: list[OutlineFilterView] = []
    returns: OutlineReturnView = OutlineReturnView()


class PackageView(_View):
    title: str
    question: str
    sql: str
    dialect: str
    shape: str
    snapshot: str
    facets: dict[str, Any]
    # The expected result: its columns, its first rows, and how many rows there are in all.
    columns: list[str]
    rows: list[list[Any]]
    total_rows: int
    # The hash of the whole result in its compared form, as the package records it.
    result_fingerprint: str
    tables: list[TableStateView]
    checks: list[CheckView]
    solver_runs: list[SolverRunView]
    advisory: list[CheckView]
    attempts: list[AttemptView]
    # Where the task came from: which run, which models, the intent. Text only.
    provenance: dict[str, str]
    # None for a task that was not drawn from the graph.
    outline: OutlineView | None


class GraphStateView(_View):
    """How some tables stand in a graph, and the joins among them."""

    snapshot: str
    tables: list[TableStateView]
    joins: list[JoinView]


# The most packages in one archive. A guess: a connection's approved tasks, for a long while.
MAX_ARCHIVE = 500


class ArchiveItem(_View):
    """One package wanted in an archive: the three ids of its place, and the task's own id for the archive's list."""

    connection_id: uuid.UUID
    run_id: uuid.UUID
    task_id: uuid.UUID
    id: uuid.UUID
    # For a frozen version: the hash its question, SQL and result must have together, and the revision it
    # is of. A package with another hash is not the one the version recorded, and the archive is refused.
    expected: str | None = None
    revision: int | None = None


class ArchiveRequest(_View):
    items: list[ArchiveItem] = Field(min_length=1, max_length=MAX_ARCHIVE)
    # With one package asked for by itself: refuse when it cannot be read. Otherwise a package that cannot
    # be read is left out and listed as such, so that one damaged package does not withhold the rest.
    strict: bool = False
    # For a frozen version: what the archive says of itself (the set, the number, the fingerprint). Written
    # as `version.json` with the tasks in order. Given one, every package must be there and as recorded.
    manifest: dict[str, Any] | None = None


class ExportRequest(_View):
    """A frozen version wanted as benchmark-style records (`utils/export_records.py`).

    Every package must be there and as the version recorded it, as for a
    version's archive. What the records hold is said by `format`, `sql` and
    `results`; `source` is what the export says of where it came from.
    """

    items: list[ArchiveItem] = Field(min_length=1, max_length=MAX_ARCHIVE)
    format: str
    sql: bool = True
    results: bool = True
    db_id: str
    source: dict[str, Any]
    made_at: str
    # The build whose graph describes the tables. None when the connection has no graph now.
    build_id: uuid.UUID | None = None
    # Whether columns marked as personal data or excluded are left out of that description.
    hide_personal_names: bool = False


class CheckRequest(_View):
    """Packages to look at without sending any of them: is each readable, and what does it hold."""

    items: list[ArchiveItem] = Field(min_length=1, max_length=MAX_ARCHIVE)


class PackageCheck(_View):
    """What one package is: the hash of its expected result and the state of the tables it reads, or why it
    cannot be read. Nothing of its contents."""

    id: uuid.UUID
    result_fingerprint: str = ""
    # A hash of its question, its reference SQL and its expected result together: what a version records.
    content_fingerprint: str = ""
    tables: list[TableStateView] = []
    problem: str = ""


class CheckResult(_View):
    checks: list[PackageCheck]


def view(package: TaskPackage, rows: int) -> PackageView:
    """A package as a task's page shows it, with at most `rows` rows of its result."""
    solver_runs: list[SolverRunView] = []
    for check in package.checks:
        if check.name == SOLVERS_AGREE:
            runs = check.data.get("runs", [])
            solver_runs = [SolverRunView(**{k: r[k] for k in _RUN_FIELDS if k in r}) for r in runs]
    return PackageView(
        title=package.title,
        question=package.question,
        sql=package.sql,
        dialect=package.dialect,
        shape=package.shape,
        snapshot=package.snapshot,
        facets=package.facets,
        columns=list(package.columns),
        rows=[list(r) for r in package.rows[:rows]],
        total_rows=len(package.rows),
        result_fingerprint=result_hash(package.columns, package.rows),
        tables=[TableStateView(**t.model_dump()) for t in package.tables],
        checks=[CheckView(name=c.name, passed=c.passed, detail=c.detail) for c in package.checks],
        solver_runs=solver_runs,
        advisory=[CheckView(name=c.name, passed=c.passed, detail=c.detail) for c in package.advisory],
        attempts=[
            AttemptView(
                question=a.get("question"),
                sql=a.get("sql"),
                error=str(a.get("error") or ""),
                refused_by=str(a.get("refused_by") or ""),
                reason=str(a.get("reason") or ""),
            )
            for a in package.attempts
        ],
        provenance={str(k): str(v) for k, v in package.provenance.items() if v is not None},
        outline=OutlineView.model_validate(package.outline) if package.outline else None,
    )
