"""Build a graph store, and put it in place only when it is whole.

A build (docs/DESIGN.md, sections 2 and 3):

1. reads the schema and keeps the tables in scope;
2. profiles each table's columns and gives each column a role;
3. marks columns that hold personal data, by name and by the shape of values;
4. reads the distinct values of the columns whose role allows it, within caps;
5. records a snapshot of the scope: each table's columns, row count and checksum;
6. writes all of it to a new store beside the one in use, and swaps it in.

A build can be watched and stopped: it calls a function at each stage and
after each table, and whatever that function raises ends the build, which
removes what it had written and leaves the store in use as it was.

A build that fails leaves the previous store exactly as it was (GRF-11). Every
cap that was reached, and every column left out and why, is in the report
(GRF-5, GRF-10). Inferred joins are added to the build by the next slice.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import ConnectorError, GraphError
from graph_task_factory.engine.graph import describes as describes_module
from graph_task_factory.engine.graph import joins as joins_module
from graph_task_factory.engine.graph import pii
from graph_task_factory.engine.graph.decisions import Decisions, Pair, Ref
from graph_task_factory.engine.graph.joins import Candidate, InferredJoin, Measured, unmeasured_join
from graph_task_factory.engine.graph.roles import INDEXED_ROLES, Role, decide_role
from graph_task_factory.engine.graph.store import ColumnFacts, GraphCounts, GraphStore, StoredValue, usable_join
from graph_task_factory.engine.models import ColumnInfo, ColumnProfile, DataType, SchemaInfo, TableInfo

# Types whose columns are profiled. Binary and other types hold nothing to look up.
_PROFILED = frozenset(
    {DataType.TEXT, DataType.INTEGER, DataType.NUMBER, DataType.BOOLEAN, DataType.DATE, DataType.DATETIME}
)


@dataclass(frozen=True)
class BuildOptions:
    """The limits of one build. Every default is a starting value.

    The two value caps come from measuring what a store costs in memory
    (docs/ROADMAP.md, slice E2): roughly 1 KB per value, so 300,000 values
    keeps one open store under about half a GB.
    """

    # Tables and views to use. None means every one the account can see.
    scope: tuple[str, ...] | None = None
    values_per_column: int = 5_000
    values_per_connection: int = 300_000
    # A value longer than this is a sentence, not something a question names.
    max_value_length: int = 200
    # Tables with more rows than this are profiled and read from a sample.
    sample_above_rows: int = 200_000
    # Statements a build may send to the source (GRF-10).
    max_queries: int = 5_000
    # Tables with more rows than this get no checksum; they are tracked by row count.
    checksum_max_rows: int = 1_000_000
    # Values read to test a column's shape when its distinct values were not read.
    shape_sample: int = 200
    # Distinct values of each side looked at when the source measures an overlap.
    overlap_sample: int = joins_module.OVERLAP_SAMPLE
    # An inferred join at or above this confidence can be used to make tasks (GEN-2).
    trust_joins_from: float = 0.8
    infer_joins: bool = True
    detect_personal_data: bool = True
    personal_data_by_values: bool = True
    personal_data_words: tuple[str, ...] = pii.DEFAULT_NAME_WORDS
    # Whether a column marked as personal data may be a join key. A join compares
    # values inside the database and reads none out, so by default it may.
    personal_data_join_keys: bool = True
    # What people decided about this graph. Outranks everything inferred here.
    decisions: Decisions = field(default_factory=Decisions)


# The stages of a build, in the order they happen.
READING_SCHEMA, READING_TABLES, WRITING, FINDING_JOINS, FINISHING = (
    "reading the schema",
    "reading tables",
    "writing the graph",
    "finding joins",
    "finishing",
)
STAGES = (READING_SCHEMA, READING_TABLES, WRITING, FINDING_JOINS, FINISHING)


@dataclass(frozen=True)
class BuildProgress:
    """Where a build has got to: its stage and, where a stage has countable steps, how many are done."""

    stage: str
    # Tables read of those in scope, or pairs of columns measured of those proposed. 0 of 0 for a stage with no steps.
    done: int = 0
    total: int = 0


# Called with each step of a build. It may raise to stop the build
# (`errors.BuildStopped` is there for that); it should return quickly, since
# the build waits for it.
ProgressFn = Callable[[BuildProgress], None]


def _silent(_progress: BuildProgress) -> None:
    """The progress function of a build nobody is watching."""


@dataclass(frozen=True)
class BuildReport:
    path: Path
    counts: GraphCounts
    snapshot: str
    # Seconds reading the source database, and seconds writing the store.
    read_seconds: float
    write_seconds: float
    disk_bytes: int
    # Whether an earlier store at `path` was replaced.
    replaced: bool
    queries: int = 0
    roles: dict[str, int] = field(default_factory=dict)
    # Why columns were not indexed, with how many for each reason.
    not_indexed: dict[str, int] = field(default_factory=dict)
    personal_by_name: int = 0
    personal_by_values: int = 0
    # Columns with more distinct values than the per-column cap.
    columns_truncated: int = 0
    # Tables read from a sample, and tables without a checksum.
    tables_sampled: tuple[str, ...] = ()
    tables_without_checksum: tuple[str, ...] = ()
    # Caps that stopped the build doing more, in words.
    caps_reached: tuple[str, ...] = ()
    # Values that would have been indexed with no cap per connection.
    values_wanted: int = 0
    # Joins inferred, how many are strong enough to make tasks from, and how
    # many were proposed by each kind of evidence.
    joins_inferred: int = 0
    joins_trusted: int = 0
    joins_by_evidence: dict[str, int] = field(default_factory=dict)
    # Pairs of columns looked at, how many the source was asked about, and how
    # many could not be measured (with the reasons).
    join_pairs: int = 0
    join_pairs_asked_of_source: int = 0
    join_pairs_not_measured: dict[str, int] = field(default_factory=dict)
    # Column names shared by too many tables to say which join.
    noise_names: tuple[str, ...] = ()
    # Seconds proposing and measuring joins, which reads both the store and the source.
    join_seconds: float = 0.0
    # What people's decisions came to in this graph.
    personal_by_person: int = 0
    columns_included: int = 0
    columns_excluded: int = 0
    joins_confirmed: int = 0
    joins_rejected: int = 0
    # Joins a person added that nothing here proposed.
    joins_recorded: int = 0
    # Joins left out because a column is personal data and the setting forbids such join keys.
    joins_blocked: int = 0
    notes_written: int = 0
    # Code columns linked to the column that says what their codes mean, those a person rejected, and those whose
    # meanings could not be read, in words (GRF-9).
    codes_described: int = 0
    descriptions_rejected: int = 0
    descriptions_not_read: tuple[str, ...] = ()
    # Decisions with nothing to apply to, in words: a column or a table that is not in the graph.
    decisions_not_applied: tuple[str, ...] = ()


def directory_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def in_scope(schema: SchemaInfo, scope: tuple[str, ...] | None) -> SchemaInfo:
    """The schema cut down to the scope. A name the database does not have is an error."""
    if scope is None:
        return schema
    known = {t.name for t in schema.tables}
    missing = sorted(set(scope) - known)
    if missing:
        raise GraphError(f"Not in the database: {', '.join(missing)}")
    wanted = set(scope)
    return schema.model_copy(update={"tables": tuple(t for t in schema.tables if t.name in wanted)})


def columns_signature(table: TableInfo) -> str:
    """A hash of a table's columns and their types, in order. Changes when the shape does."""
    text = "\n".join(f"{c.position}\t{c.name}\t{c.native_type}\t{int(c.nullable)}" for c in table.columns)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def snapshot_id(tables: list[dict]) -> str:
    """One short id for the state of every table in scope."""
    text = "\n".join(
        f"{t['name']}\t{t['signature']}\t{t['rows']}\t{t['checksum']}" for t in sorted(tables, key=lambda t: t["name"])
    )
    return "s-" + hashlib.sha256(text.encode()).hexdigest()[:7]


class _Budget:
    """Keeps a build to its cap on statements sent to the source."""

    def __init__(self, connector: Connector, limit: int) -> None:
        self._connector, self._start, self._limit = connector, connector.queries_sent, limit
        self.exhausted = False

    @property
    def used(self) -> int:
        return self._connector.queries_sent - self._start

    def allows(self, queries: int = 1) -> bool:
        if self.used + queries > self._limit:
            self.exhausted = True
            return False
        return True


@dataclass
class _Gathered:
    facts: list[ColumnFacts] = field(default_factory=list)
    values: list[StoredValue] = field(default_factory=list)
    snapshot: list[dict] = field(default_factory=list)
    sampled: list[str] = field(default_factory=list)
    no_checksum: list[str] = field(default_factory=list)
    caps: list[str] = field(default_factory=list)
    # Values that would be indexed with no cap per connection.
    wanted: int = 0


def _gather(
    connector: Connector, schema: SchemaInfo, options: BuildOptions, budget: _Budget, progress: ProgressFn = _silent
) -> _Gathered:
    """Everything the build reads from the source after the schema."""
    out = _Gathered()
    # (facts, values) of every column whose values may be indexed; which of them
    # fit under the connection's cap is decided once all are known.
    candidates: list[tuple[ColumnFacts, list[StoredValue]]] = []

    progress(BuildProgress(READING_TABLES, 0, len(schema.tables)))
    for number, table in enumerate(schema.tables, 1):
        estimate = table.row_count
        sample = options.sample_above_rows if estimate is not None and estimate > options.sample_above_rows else None
        profiled = [c for c in table.columns if c.data_type in _PROFILED]
        profiles: dict[str, ColumnProfile] = {}
        if profiled and budget.allows():
            profiles = {p.column: p for p in connector.profile_table(table.name, [c.name for c in profiled], sample)}
        any_profile = next(iter(profiles.values()), None)
        if any_profile is not None and any_profile.sampled:
            out.sampled.append(table.name)

        # The profile counted the table's rows unless it was sampled.
        exact_rows = any_profile.rows if any_profile is not None and not any_profile.sampled else None
        checksum = None
        rows_for_checksum = exact_rows if exact_rows is not None else estimate
        if (
            not table.is_view
            and rows_for_checksum is not None
            and rows_for_checksum <= options.checksum_max_rows
            and budget.allows()
        ):
            checksum = connector.checksum_table(table.name)
        if checksum is None:
            out.no_checksum.append(table.name)
        out.snapshot.append(
            {
                "name": table.name,
                "rows": exact_rows if exact_rows is not None else estimate,
                "checksum": checksum,
                "signature": columns_signature(table),
            }
        )

        for column in table.columns:
            fact, values = _column(connector, table, column, profiles.get(column.name), sample, budget, options)
            if values:
                candidates.append((fact, values))
            else:
                out.facts.append(fact)
        progress(BuildProgress(READING_TABLES, number, len(schema.tables)))

    # Under the connection's cap, the columns with the fewest values go first:
    # a category's handful of codes is worth more than the last thousand of a
    # long list of names, and no table loses out for coming late in the alphabet.
    room = options.values_per_connection
    cut = False
    for fact, values in sorted(candidates, key=lambda c: (len(c[1]), c[0].table, c[0].column)):
        if len(values) <= room:
            room -= len(values)
            out.facts.append(fact)
            out.values.extend(values)
        else:
            cut = True
            out.facts.append(
                replace(
                    fact,
                    indexed=False,
                    values_truncated=False,
                    not_indexed_reason="the cap on values per connection was reached",
                )
            )
    out.wanted = sum(len(v) for _, v in candidates)
    if cut:
        out.caps.append(
            f"the cap of {options.values_per_connection:,} values per connection ({out.wanted:,} were there to index)"
        )
    return out


def _column(
    connector: Connector,
    table: TableInfo,
    column: ColumnInfo,
    profile: ColumnProfile | None,
    sample: int | None,
    budget: _Budget,
    options: BuildOptions,
) -> tuple[ColumnFacts, list[StoredValue]]:
    """One column's facts and the values to index for it (none when it is not indexed)."""
    base = {
        "table": table.name,
        "column": column.name,
        "rows_read": profile.rows if profile else None,
        "non_null": profile.non_null if profile else None,
        "distinct": profile.distinct if profile else None,
        "max_length": profile.max_length if profile else None,
        "avg_length": profile.avg_length if profile else None,
        "sampled": bool(profile and profile.sampled),
    }

    def fact(role: Role, reason: str, why_not: str, personal: str = "", **more: object) -> ColumnFacts:
        return ColumnFacts(
            **base,
            role=role.value,
            role_reason=reason,
            not_indexed_reason=why_not,
            personal_data=personal,
            **more,
        )

    is_text = column.data_type is DataType.TEXT
    has_values = profile is not None and profile.non_null > 0
    ref = (table.name, column.name)
    decisions = options.decisions

    # What a person decided comes first, and costs the source nothing.
    if ref in decisions.excluded_columns:
        role = decide_role(column, profile)
        return fact(role.role, role.reason, "excluded by a person", excluded=True), []
    if ref in decisions.marked_columns:
        role = decide_role(column, profile)
        return fact(role.role, role.reason, "marked as personal data", "person: marked"), []
    included = ref in decisions.included_columns

    by_name = pii.marked_by_name(column.name, options.personal_data_words) if options.detect_personal_data else None
    # Said to be no personal data by a person: the rule's finding is recorded, and not acted on.
    overruled = f"name: {by_name}" if included and by_name else ""
    if included:
        by_name = None

    # A text column's values are read when they may be indexed. They also tell
    # dates, numbers and codes written as text apart from names.
    first = decide_role(column, profile)
    read: list[tuple[str, int]] = []
    truncated = values_sampled = False
    cap_hit = ""
    if is_text and has_values and first.role in INDEXED_ROLES and not by_name:
        if not budget.allows():
            cap_hit = "the build's query cap was reached"
        else:
            found = connector.distinct_values(table.name, column.name, options.values_per_column, sample)
            read = [(v.value, v.rows) for v in found.values]
            truncated, values_sampled = found.truncated, found.sampled
    decision = decide_role(column, profile, [v for v, _ in read]) if read else first

    # Personal data by the shape of values: from the values just read, or from a
    # small sample when none were (an identifier column can hold emails).
    by_values = None
    if (
        options.detect_personal_data
        and options.personal_data_by_values
        and is_text
        and has_values
        and not by_name
        and not included
    ):
        shapes = [v for v, _ in read]
        if not shapes and decision.role is not Role.FREE_TEXT and budget.allows():
            shapes = connector.sample_values(table.name, column.name, options.shape_sample)
        by_values = pii.marked_by_values(shapes)

    if by_name:
        return fact(decision.role, decision.reason, "marked as personal data", f"name: {by_name}"), []
    if by_values:
        return fact(decision.role, decision.reason, "marked as personal data", f"values: {by_values}"), []
    if profile is None and column.data_type in _PROFILED:
        return fact(Role.UNPROFILED, "not profiled", "the build's query cap was reached", included=overruled), []
    if decision.role not in INDEXED_ROLES:
        return fact(decision.role, decision.reason, f"role is {decision.role.value}", included=overruled), []
    if not is_text:
        return fact(decision.role, decision.reason, "not a text column", included=overruled), []
    if cap_hit:
        return fact(decision.role, decision.reason, cap_hit, included=overruled), []

    kept = [(v, n) for v, n in read if len(v) <= options.max_value_length and v.strip()]
    if not kept:
        return fact(decision.role, decision.reason, "no value short enough to index", included=overruled), []
    stored = [StoredValue(table.name, column.name, v, n, values_sampled) for v, n in kept]
    return (
        fact(decision.role, decision.reason, "", indexed=True, values_truncated=truncated, included=overruled),
        stored,
    )


@dataclass
class _JoinsFound:
    joins: list[InferredJoin] = field(default_factory=list)
    pairs: int = 0
    asked: int = 0
    not_measured: list[str] = field(default_factory=list)
    noise: list[str] = field(default_factory=list)
    # Pairs left out because a column is personal data and such join keys are not allowed.
    blocked: int = 0
    # Marks to set on joins the database declares: a person's decision, or the same refusal.
    declared_marks: list[dict[str, object]] = field(default_factory=list)
    not_applied: list[str] = field(default_factory=list)


def _infer_joins(
    store: GraphStore,
    connector: Connector,
    schema: SchemaInfo,
    facts: list[ColumnFacts],
    options: BuildOptions,
    budget: _Budget,
    progress: ProgressFn = _silent,
) -> _JoinsFound:
    """Propose pairs of columns, measure each, and keep the joins the data supports."""
    out = _JoinsFound()
    by_ref = {(f.table, f.column): f for f in facts}
    in_graph = store.values_per_column()
    shared = store.shared_values()

    named, out.noise = joins_module.name_candidates(facts, len(schema.tables))
    candidates: list[Candidate] = named + joins_module.key_name_candidates(schema, facts)
    seen = {frozenset((c.a, c.b)) for c in candidates}
    # A pair the database already declares as a foreign key is in the graph as
    # a declared join; it is not inferred again.
    declared = {
        frozenset(((t.name, column), (fk.referenced_table, referenced)))
        for t in schema.tables
        for fk in t.foreign_keys
        for column, referenced in zip(fk.columns, fk.referenced_columns, strict=False)
    }
    candidates += joins_module.value_candidates(shared, in_graph, seen)

    # What people decided. A join a person vouches for that nothing above
    # proposed becomes a candidate of its own, to be measured like the others.
    decisions = options.decisions
    vouched = decisions.joins_to_use
    proposed = {frozenset((c.a, c.b)) for c in candidates}
    for wanted in sorted(vouched - proposed - declared, key=lambda p: sorted(p)):
        if len(wanted) != 2 or any(ref not in by_ref for ref in wanted):
            out.not_applied.append("a join between " + " and ".join(".".join(r) for r in sorted(wanted)))
            continue
        a_ref, b_ref = sorted(wanted)
        candidates.append(Candidate(a_ref, b_ref, "person"))

    # A column marked as personal data may be a join key unless the workspace
    # says otherwise. A person's own word for a join still outranks the setting.
    marked = {(f.table, f.column) for f in facts if f.personal_data}

    def forbidden(columns: Pair) -> bool:
        return not options.personal_data_join_keys and columns not in vouched and any(r in marked for r in columns)

    for columns in sorted(declared, key=lambda p: sorted(p)):
        if len(columns) != 2:
            continue
        a_ref, b_ref = sorted(columns)
        if columns in decisions.rejected_joins:
            out.declared_marks.append({"a": a_ref, "b": b_ref, "status": "rejected"})
        elif forbidden(columns):
            out.blocked += 1
            out.declared_marks.append(
                {"a": a_ref, "b": b_ref, "blocked": "a column is marked as personal data, which may not be a join key"}
            )
        elif columns in vouched:
            out.declared_marks.append({"a": a_ref, "b": b_ref, "status": "confirmed"})

    done: set[frozenset[tuple[str, str]]] = set()
    progress(BuildProgress(FINDING_JOINS, 0, len(candidates)))
    for number, candidate in enumerate(candidates, 1):
        columns = frozenset((candidate.a, candidate.b))
        if columns in done or columns in declared:
            continue
        done.add(columns)
        if forbidden(columns):
            out.blocked += 1
            continue
        # Reported before a pair is measured, so that a build asked to stop
        # does not first send another query to the source.
        progress(BuildProgress(FINDING_JOINS, number - 1, len(candidates)))
        out.pairs += 1
        a, b = by_ref[candidate.a], by_ref[candidate.b]
        by_person = columns in vouched
        status = "rejected" if columns in decisions.rejected_joins else "confirmed" if by_person else "proposed"
        origin = "recorded" if candidate.evidence == "person" else "inferred"
        # Both columns' values are in the graph, whole: read the overlap there.
        whole = a.indexed and b.indexed and not a.values_truncated and not b.values_truncated
        measured: Measured | None = None
        if whole:
            n = shared.get((candidate.a, candidate.b), shared.get((candidate.b, candidate.a), 0))
            measured = Measured(in_graph.get(candidate.a, 0), n, in_graph.get(candidate.b, 0), n, "graph")
        elif not budget.allows():
            out.not_measured.append("the build's query cap was reached")
        else:
            try:
                found = connector.overlap(*candidate.a, *candidate.b, options.overlap_sample)
            except ConnectorError:
                # Two columns the database cannot compare (differing collations,
                # for one). Not a join it can perform either.
                out.not_measured.append("the database could not compare the two columns")
            else:
                out.asked += 1
                measured = Measured(
                    found.looked_a,
                    found.found_a_in_b,
                    found.looked_b,
                    found.found_b_in_a,
                    "source",
                    found.sampled,
                )
        if measured is None:
            # Not measured. A join a person vouched for is kept all the same, with no figures.
            join = unmeasured_join(candidate, a, b) if by_person else None
        else:
            join = joins_module.make_join(candidate, measured, a, b, keep_weak=by_person)
        if join is not None:
            out.joins.append(replace(join, origin=origin, status=status))
    return out


def _describe(
    store: GraphStore,
    connector: Connector,
    schema: SchemaInfo,
    gathered: _Gathered,
    options: BuildOptions,
    budget: _Budget,
) -> describes_module.DescribedFound:
    """Code columns and the columns that say what their codes mean, by the rules of `describes.py`."""
    types = {(t.name, c.name): c.data_type for t in schema.tables for c in t.columns}
    rows = {t["name"]: t.get("rows") for t in gathered.snapshot}
    pairs = describes_module.candidates(gathered.facts, store.joins(), types, rows, options.trust_joins_from)
    return describes_module.link(
        connector, schema, pairs, options.decisions.rejected_descriptions, budget.allows, options.max_value_length
    )


def _rejections_not_found(decisions: Decisions, described: describes_module.DescribedFound) -> list[str]:
    """A rejected pair the rules no longer find has nothing to apply to; it is still kept as decided."""
    found = {((d.table, d.code), (d.table, d.description)) for d in described.pairs if d.rejected}
    return [
        f"the description {b[0]}.{b[1]} of {a[0]}.{a[1]}: no longer found"
        for a, b in sorted(decisions.rejected_descriptions - found)
    ]


def _notes(schema: SchemaInfo, decisions: Decisions) -> tuple[list[dict[str, str]], list[str]]:
    """The notes that have something in the graph to be about, as rows to write; and the rest, in words."""
    columns = {(t.name, c.name) for t in schema.tables for c in t.columns}
    tables = {t.name for t in schema.tables}
    rows, no_home = [], []
    for note in decisions.notes:
        there = (note.table, note.column) in columns if note.column else note.table in tables
        if there and note.text.strip():
            rows.append({"table": note.table, "column": note.column, "text": note.text.strip(), "author": note.author})
        elif not there:
            no_home.append(f"a note on {note.table}{'.' + note.column if note.column else ''}")
    return rows, no_home


def _columns_not_found(schema: SchemaInfo, decisions: Decisions) -> list[str]:
    """Decisions about columns that are not in the scope, in words."""
    columns = {(t.name, c.name) for t in schema.tables for c in t.columns}
    decided: dict[str, frozenset[Ref]] = {
        "an exclusion of": decisions.excluded_columns,
        "an inclusion of": decisions.included_columns,
        "a mark on": decisions.marked_columns,
    }
    return [f"{what} {'.'.join(ref)}" for what, refs in decided.items() for ref in sorted(refs) if ref not in columns]


def build_graph(
    connector: Connector,
    path: Path,
    source_id: str,
    options: BuildOptions | None = None,
    progress: ProgressFn | None = None,
) -> BuildReport:
    """Build `connector`'s graph into a new store and put it at `path`.

    `progress` is called at each stage, after each table and before each pair
    of columns is measured. Whatever it raises ends the build: what was written
    is removed, the store at `path` is untouched, and the exception goes to the
    caller. Nothing is reported once the new store is in place, so a build
    cannot be stopped after the point where stopping would leave it half done.

    The swap is two renames, the old store aside and the new one in. A reader
    that already has the old store open keeps reading it; a reader that opens
    `path` in the instant between the two renames finds no store and reports
    that, which is why the platform points connections at stores by record and
    not by a fixed path (docs/TDD.md, section 6.2).
    """
    options = options or BuildOptions()
    progress = progress or _silent
    # The process id keeps two builds of the same store from writing over each
    # other's work folder; leftovers from a killed build are cleared first.
    building = path.with_name(f"{path.name}.building-{os.getpid()}")
    retired = path.with_name(f"{path.name}.retired-{os.getpid()}")
    for leftover in (building, retired):
        shutil.rmtree(leftover, ignore_errors=True)

    started = time.monotonic()
    queries_before = connector.queries_sent
    progress(BuildProgress(READING_SCHEMA))
    schema = in_scope(connector.read_schema(), options.scope)
    budget = _Budget(connector, options.max_queries)
    gathered = _gather(connector, schema, options, budget, progress)
    snapshot = snapshot_id(gathered.snapshot)
    read_seconds = time.monotonic() - started

    started = time.monotonic()
    try:
        progress(BuildProgress(WRITING))
        with GraphStore.create(building) as store:
            store.write_schema(schema, source_id)
            store.write_snapshot(snapshot, gathered.snapshot)
            store.write_column_facts(gathered.facts)
            store.write_values(gathered.values)
            inferred = _JoinsFound()
            described = describes_module.DescribedFound()
            join_seconds = 0.0
            if options.infer_joins:
                # Done here because the overlaps of indexed columns are read
                # from the store that was just written.
                started_joins = time.monotonic()
                inferred = _infer_joins(store, connector, schema, gathered.facts, options, budget, progress)
                store.write_joins(asdict(j) for j in inferred.joins)
                store.mark_declared_joins(inferred.declared_marks)
                # After the joins, since a lookup is a table some other one joins to.
                described = _describe(store, connector, schema, gathered, options, budget)
                store.write_describes(
                    {
                        "table": d.table,
                        "code": d.code,
                        "description": d.description,
                        "status": "rejected" if d.rejected else "linked",
                        "meanings": d.meanings,
                    }
                    for d in described.pairs
                )
                join_seconds = time.monotonic() - started_joins
            notes, no_home = _notes(schema, options.decisions)
            store.write_notes(notes)
            counts = store.counts()
            # The last moment a build can be stopped: after this, the new store goes in.
            progress(BuildProgress(FINISHING))
    except BaseException:
        shutil.rmtree(building, ignore_errors=True)
        raise
    write_seconds = time.monotonic() - started - join_seconds

    replaced = path.exists()
    if replaced:
        path.rename(retired)
    try:
        building.rename(path)
    except BaseException:
        if replaced:
            retired.rename(path)
        shutil.rmtree(building, ignore_errors=True)
        raise
    shutil.rmtree(retired, ignore_errors=True)

    facts = gathered.facts
    return BuildReport(
        path=path,
        counts=counts,
        snapshot=snapshot,
        read_seconds=read_seconds,
        write_seconds=write_seconds,
        join_seconds=join_seconds,
        disk_bytes=directory_size(path),
        replaced=replaced,
        queries=connector.queries_sent - queries_before,
        roles=dict(Counter(f.role for f in facts).most_common()),
        not_indexed=dict(Counter(f.not_indexed_reason for f in facts if not f.indexed).most_common()),
        personal_by_name=sum(1 for f in facts if f.personal_data.startswith("name:")),
        personal_by_values=sum(1 for f in facts if f.personal_data.startswith("values:")),
        columns_truncated=sum(1 for f in facts if f.values_truncated),
        tables_sampled=tuple(gathered.sampled),
        tables_without_checksum=tuple(gathered.no_checksum),
        caps_reached=tuple(gathered.caps)
        + ((f"the cap of {options.max_queries:,} queries to the source",) if budget.exhausted else ()),
        joins_inferred=len(inferred.joins),
        joins_trusted=sum(1 for j in inferred.joins if usable_join(asdict(j), options.trust_joins_from)),
        joins_by_evidence=dict(Counter(j.evidence for j in inferred.joins).most_common()),
        join_pairs=inferred.pairs,
        join_pairs_asked_of_source=inferred.asked,
        join_pairs_not_measured=dict(Counter(inferred.not_measured).most_common()),
        noise_names=tuple(inferred.noise),
        values_wanted=gathered.wanted,
        personal_by_person=sum(1 for f in facts if f.personal_data.startswith("person:")),
        columns_included=sum(1 for f in facts if f.included),
        columns_excluded=sum(1 for f in facts if f.excluded),
        joins_confirmed=sum(1 for j in inferred.joins if j.status == "confirmed")
        + sum(1 for m in inferred.declared_marks if m.get("status") == "confirmed"),
        joins_rejected=sum(1 for j in inferred.joins if j.status == "rejected")
        + sum(1 for m in inferred.declared_marks if m.get("status") == "rejected"),
        joins_recorded=sum(1 for j in inferred.joins if j.origin == "recorded"),
        joins_blocked=inferred.blocked,
        notes_written=len(notes),
        codes_described=sum(1 for d in described.pairs if not d.rejected),
        descriptions_rejected=sum(1 for d in described.pairs if d.rejected),
        descriptions_not_read=tuple(described.not_read),
        decisions_not_applied=tuple(
            _columns_not_found(schema, options.decisions)
            + no_home
            + inferred.not_applied
            + _rejections_not_found(options.decisions, described)
        ),
    )
