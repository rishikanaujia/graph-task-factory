"""A Relate store holding one source database's graph.

What is written so far (docs/DESIGN.md, section 3):

    (:Source {id})-[:HAS_TABLE]->(:Table {name})-[:HAS_COLUMN]->(:Column {key})
    (:Column)-[:JOINS {origin: 'declared'}]->(:Column)      one per column pair of a declared foreign key
    (:Column)-[:HAS_VALUE {stored, rows, sampled}]->(:Value {text})

A `Value` is shared: its `text` is the value lower-cased and trimmed, and it is
one node however many columns hold it. The spelling as stored and the number of
rows belong to the edge, because they differ from column to column.

    (:Column)-[:JOINS {origin: 'inferred', status: 'proposed', evidence, confidence, ...}]->(:Column)

An inferred join carries how it was proposed and what was measured, so a person
can judge it and a task is drawn only from joins strong enough to trust.

Relate allows one writing process per store (tried on 1.5.0: a second writer
gets "storage locked"), and a store kept as a directory can be read by other
processes while it is written. So a store is opened one of two ways and the two
never mix: `GraphStore.create` to write a new one, `GraphStore.open` to read.

The only module that imports Relate or contains Cypher.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import relate

from graph_task_factory.engine.errors import GraphError
from graph_task_factory.engine.models import (
    ColumnInfo,
    DatabaseType,
    DataType,
    ForeignKey,
    SchemaInfo,
    TableInfo,
)

# Raised when a change to what is stored would make an older store unreadable.
# A store written with another number is refused, never half-read.
FORMAT = 5

# Rows sent per statement. Relate refuses a single commit over 64 MiB; a
# thousand small maps is far below that and keeps each statement quick.
BATCH = 1000

# Joins a table's name and a column's name into the column's key. A control
# character, because a name can hold any printable one.
_SEP = "\x1f"

_CONSTRAINTS = (
    "CREATE CONSTRAINT source_id IF NOT EXISTS FOR (s:Source) REQUIRE s.id IS UNIQUE",
    "CREATE CONSTRAINT table_name IF NOT EXISTS FOR (t:Table) REQUIRE t.name IS UNIQUE",
    "CREATE CONSTRAINT column_key IF NOT EXISTS FOR (c:Column) REQUIRE c.key IS UNIQUE",
    "CREATE CONSTRAINT value_text IF NOT EXISTS FOR (v:Value) REQUIRE v.text IS UNIQUE",
    # Words of a value's text, so that a value can be found from part of it
    # (grounding a question: "Harvard Cross-Enrollment Program" finds "... Prog").
    "CREATE FULLTEXT INDEX value_words IF NOT EXISTS FOR (v:Value) ON EACH [v.text]",
)


def column_key(table: str, column: str) -> str:
    return f"{table}{_SEP}{column}"


def normalise(value: str) -> str:
    """The text a value is found by: trimmed and case-folded.

    Two stored spellings that differ only in case or outer spaces are the same
    `Value` node, each with its own edge carrying the spelling as stored.
    """
    return value.strip().casefold()


@dataclass(frozen=True)
class ColumnFacts:
    """What a build learned about one column, to be written onto its node."""

    table: str
    column: str
    role: str
    role_reason: str
    # None for a column that was not profiled.
    rows_read: int | None = None
    non_null: int | None = None
    distinct: int | None = None
    max_length: int | None = None
    avg_length: float | None = None
    sampled: bool = False
    # Whether its values are in the graph, and if not, why not (GRF-5).
    indexed: bool = False
    not_indexed_reason: str = ""
    # More distinct values exist than were indexed.
    values_truncated: bool = False
    # Why the column is marked as personal data: "name: email", "values: phone
    # number", "person: marked", or "" when it is not marked (GRF-17).
    personal_data: str = ""
    # A person excluded the column: its values were not read, and no task uses it.
    excluded: bool = False
    # What the rules would have marked it for, when a person said it is not personal data ("name: email").
    included: str = ""

    @property
    def off_limits(self) -> bool:
        """No task may filter on it, return it or total it: it is personal data, or a person excluded it."""
        return bool(self.personal_data) or self.excluded


@dataclass(frozen=True)
class StoredValue:
    table: str
    column: str
    stored: str
    rows: int
    sampled: bool = False


@dataclass(frozen=True)
class ValueHome:
    """One column that holds a value, with the spelling stored there."""

    table: str
    column: str
    stored: str
    rows: int
    role: str


def _batches(rows: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    for start in range(0, len(rows), BATCH):
        yield rows[start : start + BATCH]


@dataclass(frozen=True)
class GraphCounts:
    tables: int
    columns: int
    declared_joins: int
    # Distinct value texts, and the column-to-value edges that hold them.
    values: int = 0
    value_edges: int = 0
    indexed_columns: int = 0
    inferred_joins: int = 0


def usable_join(join: dict[str, Any], trust_from: float) -> bool:
    """Whether a join may be used to make or to check a task (GEN-2). The one rule, used everywhere.

    Never one a person rejected, or one a setting forbids. Otherwise: one the
    database declares, one a person confirmed or added, or one inferred with
    at least `trust_from` confidence.
    """
    if join.get("status") == "rejected" or join.get("blocked"):
        return False
    if join["origin"] == "declared" or join.get("status") == "confirmed":
        return True
    return (join.get("confidence") or 0) >= trust_from


# The most pairs of columns that share values read from the graph at once. A database whose columns all
# hold the same few values has a pair for every two of them. Well above what is proposed from them.
MAX_SHARED_PAIRS = 50_000


class GraphStore:
    """One graph store, open either for writing a new graph or for reading."""

    def __init__(self, path: Path, connection: relate.Connection, writable: bool) -> None:
        self.path = path
        self._conn: relate.Connection | None = connection
        self.writable = writable

    # -- opening
    @classmethod
    def create(cls, path: Path) -> Self:
        """A new, empty store at `path`, open for writing.

        `path` must not exist: a store is written once, whole, and never
        written into again. A rebuild writes a new store beside the old one
        (`build_graph`).
        """
        if path.exists():
            raise GraphError(f"A store already exists at {path}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            store = cls(path, relate.connect(str(path)), writable=True)
            for statement in _CONSTRAINTS:
                store._run(statement)
        except relate.Error as e:
            raise GraphError(f"Could not create a store at {path}: {e}") from e
        return store

    @classmethod
    def open(cls, path: Path) -> Self:
        """An existing store, open read-only. Refuses a store of another format."""
        if not path.is_dir():
            # Relate would create an empty store here; a reader must never do that.
            raise GraphError(f"No graph store at {path}")
        try:
            store = cls(path, relate.connect(str(path), read_only=True), writable=False)
        except relate.Error as e:
            raise GraphError(f"Could not open the store at {path}: {e}") from e
        rows = store._run("MATCH (s:Source) RETURN s.format AS format")
        if len(rows) != 1 or rows[0]["format"] != FORMAT:
            found = [r["format"] for r in rows]
            store.close()
            raise GraphError(f"The store at {path} is not a format {FORMAT} graph (found {found or 'no source'})")
        return store

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    # -- helpers
    def _run(self, cypher: str, params: dict[str, Any] | None = None) -> list[Any]:
        """Run one statement. Values go in `params`, never into the statement text."""
        if self._conn is None:
            raise GraphError("The store is closed")
        try:
            return self._conn.execute(cypher, params or {}).fetchall()
        except relate.Error as e:
            raise GraphError(f"Graph query failed: {e}") from e

    def _write_all(self, cypher: str, rows: Iterable[dict[str, Any]]) -> None:
        for batch in _batches(list(rows)):
            self._run(cypher, {"rows": batch})

    # -- writing
    def write_schema(self, schema: SchemaInfo, source_id: str) -> None:
        """Write a database's tables, columns and declared keys. Once per store.

        All of it is one transaction: a store holds the whole schema or none.
        """
        if not self.writable or self._conn is None:
            raise GraphError("This store is open read-only")
        if self._run("MATCH (s:Source) RETURN count(s) AS n")[0]["n"]:
            raise GraphError("This store already holds a schema")
        self._conn.autocommit = False
        try:
            self._run(
                "CREATE (:Source {id: $id, format: $format, database_type: $type, database: $database, built_at: $at})",
                {
                    "id": source_id,
                    "format": FORMAT,
                    "type": schema.database_type.value,
                    "database": schema.database,
                    "at": datetime.now(UTC).isoformat(timespec="seconds"),
                },
            )
            self._write_all(
                "UNWIND $rows AS r MATCH (s:Source) "
                "CREATE (s)-[:HAS_TABLE]->(:Table {name: r.name, is_view: r.is_view, row_count: r.row_count, "
                "row_count_exact: r.row_count_exact, primary_key: r.primary_key})",
                (
                    {
                        "name": t.name,
                        "is_view": t.is_view,
                        "row_count": t.row_count,
                        "row_count_exact": t.row_count_exact,
                        "primary_key": list(t.primary_key),
                    }
                    for t in schema.tables
                ),
            )
            self._write_all(
                "UNWIND $rows AS r MATCH (t:Table {name: r.table}) "
                "CREATE (t)-[:HAS_COLUMN]->(:Column {key: r.key, table: r.table, name: r.name, "
                "data_type: r.data_type, native_type: r.native_type, nullable: r.nullable, "
                "position: r.position})",
                (
                    {
                        "key": column_key(t.name, c.name),
                        "table": t.name,
                        "name": c.name,
                        "data_type": c.data_type.value,
                        "native_type": c.native_type,
                        "nullable": c.nullable,
                        "position": c.position,
                    }
                    for t in schema.tables
                    for c in t.columns
                ),
            )
            # One JOINS edge per column pair. `key` numbers the foreign keys of a
            # table and `part` orders the pairs of one, so a key over several
            # columns can be put back together.
            self._write_all(
                "UNWIND $rows AS r MATCH (a:Column {key: r.from}), (b:Column {key: r.to}) "
                "CREATE (a)-[:JOINS {origin: 'declared', key: r.key, part: r.part}]->(b)",
                (
                    {
                        "from": column_key(t.name, column),
                        "to": column_key(fk.referenced_table, referenced),
                        "key": number,
                        "part": part,
                    }
                    for t in schema.tables
                    for number, fk in enumerate(t.foreign_keys)
                    # A key that names no referenced columns (SQLite allows it)
                    # has no column pairs to draw; it is kept out of the graph.
                    for part, (column, referenced) in enumerate(zip(fk.columns, fk.referenced_columns, strict=False))
                ),
            )
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise
        finally:
            self._conn.autocommit = True

    def write_snapshot(self, snapshot_id: str, tables: list[dict[str, Any]]) -> None:
        """Record the snapshot: its id on the source, each table's fingerprint on the table.

        Each of `tables` has `name`, `rows` (exact, or None), `checksum` (or
        None) and `signature` (a hash of its columns and their types).
        """
        self._require_writable()
        self._run("MATCH (s:Source) SET s.snapshot = $id", {"id": snapshot_id})
        self._write_all(
            "UNWIND $rows AS r MATCH (t:Table {name: r.name}) "
            "SET t.snapshot_rows = r.rows, t.checksum = r.checksum, t.signature = r.signature",
            tables,
        )

    def write_column_facts(self, facts: Iterable[ColumnFacts]) -> None:
        """Set each column's profile, role and indexing outcome."""
        self._require_writable()
        self._write_all(
            "UNWIND $rows AS r MATCH (c:Column {key: r.key}) "
            "SET c.role = r.role, c.role_reason = r.role_reason, c.rows_read = r.rows_read, "
            "c.non_null = r.non_null, c.distinct = r.distinct, c.max_length = r.max_length, "
            "c.avg_length = r.avg_length, c.sampled = r.sampled, c.indexed = r.indexed, "
            "c.not_indexed_reason = r.not_indexed_reason, c.values_truncated = r.values_truncated, "
            "c.personal_data = r.personal_data, c.excluded = r.excluded, c.included = r.included",
            (
                {
                    "key": column_key(f.table, f.column),
                    "role": f.role,
                    "role_reason": f.role_reason,
                    "rows_read": f.rows_read,
                    "non_null": f.non_null,
                    "distinct": f.distinct,
                    "max_length": f.max_length,
                    "avg_length": f.avg_length,
                    "sampled": f.sampled,
                    "indexed": f.indexed,
                    "not_indexed_reason": f.not_indexed_reason,
                    "values_truncated": f.values_truncated,
                    "personal_data": f.personal_data,
                    "excluded": f.excluded,
                    "included": f.included,
                }
                for f in facts
            ),
        )

    def write_values(self, values: Iterable[StoredValue]) -> int:
        """Add stored values to the graph. Returns how many were written.

        Each batch is its own commit: a connection's values can exceed what
        Relate accepts in one commit, and the store being written is not in use
        until the build swaps it in, so it need not be all-or-nothing here.
        A value that is empty once trimmed is not written.
        """
        self._require_writable()
        rows = [
            {
                "key": column_key(v.table, v.column),
                "text": normalise(v.stored),
                "stored": v.stored,
                "rows": v.rows,
                "sampled": v.sampled,
            }
            for v in values
            if v.stored.strip()
        ]
        self._write_all(
            "UNWIND $rows AS r MATCH (c:Column {key: r.key}) MERGE (v:Value {text: r.text}) "
            "CREATE (c)-[:HAS_VALUE {stored: r.stored, rows: r.rows, sampled: r.sampled}]->(v)",
            rows,
        )
        return len(rows)

    def _require_writable(self) -> None:
        if not self.writable or self._conn is None:
            raise GraphError("This store is open read-only")

    # -- reading
    def source(self) -> dict[str, Any]:
        """The source's identity: id, database type and name, when built, snapshot."""
        (row,) = self._run(
            "MATCH (s:Source) RETURN s.id AS id, s.database_type AS database_type, "
            "s.database AS database, s.built_at AS built_at, s.snapshot AS snapshot"
        )
        return dict(row)

    def column_facts(self, table: str | None = None) -> list[ColumnFacts]:
        """What the build recorded about each column, of one table or of all."""
        where = "WHERE c.table = $table " if table is not None else ""
        rows = self._run(
            f"MATCH (c:Column) {where}"
            "RETURN c.table AS table, c.name AS column, c.role AS role, c.role_reason AS role_reason, "
            "c.rows_read AS rows_read, c.non_null AS non_null, c.distinct AS distinct, "
            "c.max_length AS max_length, c.avg_length AS avg_length, c.sampled AS sampled, "
            "c.indexed AS indexed, c.not_indexed_reason AS not_indexed_reason, "
            "c.values_truncated AS values_truncated, c.personal_data AS personal_data, "
            "c.excluded AS excluded, c.included AS included "
            "ORDER BY c.table, c.position",
            {"table": table} if table is not None else {},
        )
        return [
            ColumnFacts(
                **{
                    **dict(r),
                    "role": r["role"] or "",
                    "role_reason": r["role_reason"] or "",
                    "sampled": bool(r["sampled"]),
                    "indexed": bool(r["indexed"]),
                    "not_indexed_reason": r["not_indexed_reason"] or "",
                    "values_truncated": bool(r["values_truncated"]),
                    "personal_data": r["personal_data"] or "",
                    "excluded": bool(r["excluded"]),
                    "included": r["included"] or "",
                }
            )
            for r in rows
        ]

    def values_of(self, table: str, column: str) -> list[tuple[str, int]]:
        """A column's indexed values as stored, most frequent first."""
        rows = self._run(
            "MATCH (c:Column {key: $key})-[h:HAS_VALUE]->(:Value) "
            "RETURN h.stored AS stored, h.rows AS rows ORDER BY h.rows DESC, h.stored",
            {"key": column_key(table, column)},
        )
        return [(r["stored"], r["rows"]) for r in rows]

    def find_value(self, text_: str) -> list[ValueHome]:
        """Every column that holds this value, whatever its case, largest first."""
        rows = self._run(
            "MATCH (v:Value {text: $text})<-[h:HAS_VALUE]-(c:Column) "
            "RETURN c.table AS table, c.name AS column, h.stored AS stored, h.rows AS rows, c.role AS role "
            "ORDER BY h.rows DESC, c.table, c.name",
            {"text": normalise(text_)},
        )
        return [ValueHome(**dict(r)) for r in rows]

    def write_joins(self, joins: Iterable[dict[str, Any]]) -> None:
        """Add joins that are not declared keys. Each row is an `InferredJoin` as a dict.

        `origin` is `inferred`, or `recorded` for one a person added; `status`
        is `proposed`, `confirmed` or `rejected`.
        """
        self._require_writable()
        self._write_all(
            "UNWIND $rows AS r MATCH (a:Column {key: r.from}), (b:Column {key: r.to}) "
            "CREATE (a)-[:JOINS {origin: r.origin, status: r.status, evidence: r.evidence, "
            "measured: r.measured, shared: r.shared, overlap_from: r.overlap_from, overlap_to: r.overlap_to, "
            "unique_from: r.unique_from, unique_to: r.unique_to, cardinality: r.cardinality, "
            "confidence: r.confidence, partial: r.partial}]->(b)",
            (
                {
                    **j,
                    "from": column_key(j["from_table"], j["from_column"]),
                    "to": column_key(j["to_table"], j["to_column"]),
                }
                for j in joins
            ),
        )

    def write_describes(self, pairs: Iterable[dict[str, Any]]) -> None:
        """Link code columns to the columns that say what their codes mean (GRF-9). Each row: `table`, `code`,
        `description`, `status` (`linked`, or `rejected` by a person) and `meanings`, a list of [code, meaning]
        as stored, empty for a rejected pair. The meanings are kept as one JSON text."""
        self._require_writable()
        self._write_all(
            "UNWIND $rows AS r MATCH (a:Column {key: r.code}), (b:Column {key: r.description}) "
            "CREATE (a)-[:DESCRIBES {status: r.status, meanings: r.meanings}]->(b)",
            (
                {
                    "code": column_key(p["table"], p["code"]),
                    "description": column_key(p["table"], p["description"]),
                    "status": p["status"],
                    "meanings": json.dumps([list(m) for m in p["meanings"]]),
                }
                for p in pairs
            ),
        )

    def describes(self, table: str | None = None) -> list[dict[str, Any]]:
        """Every code column linked to the column that describes it, of one table or of all: `table`, `code`,
        `description`, `status` and `meanings`, a dict of each code to its meaning. Rejected pairs too, with no
        meanings; sorted."""
        rows = self._run(
            "MATCH (a:Column)-[d:DESCRIBES]->(b:Column) WHERE $table IS NULL OR a.table = $table "
            "RETURN a.table AS table, a.name AS code, b.name AS description, d.status AS status, "
            "d.meanings AS meanings",
            {"table": table},
        )
        found = [
            {
                "table": r["table"],
                "code": r["code"],
                "description": r["description"],
                "status": r["status"],
                "meanings": {c: m for c, m in json.loads(r["meanings"] or "[]")},
            }
            for r in rows
        ]
        return sorted(found, key=lambda r: (r["table"], r["code"]))

    def mark_declared_joins(self, marks: Iterable[dict[str, Any]]) -> None:
        """Set what a person decided, or what a setting forbids, on joins the database declares.

        Each row names the two columns (`a`, `b`, each a table and a column)
        and gives `status` (`confirmed` or `rejected`) or `blocked`, a sentence
        saying why the join may not be used. The join is matched in either
        direction.
        """
        self._require_writable()
        self._write_all(
            "UNWIND $rows AS r MATCH (a:Column)-[j:JOINS {origin: 'declared'}]-(b:Column) "
            "WHERE a.key = r.a AND b.key = r.b SET j.status = r.status, j.blocked = r.blocked",
            (
                {
                    "a": column_key(*m["a"]),
                    "b": column_key(*m["b"]),
                    "status": m.get("status"),
                    "blocked": m.get("blocked"),
                }
                for m in marks
            ),
        )

    def write_notes(self, notes: Iterable[dict[str, Any]]) -> None:
        """Write what people noted about tables and columns. Each row: `table`, `column` ("" for the table), `text`,
        `author`. A note about something that is not in the graph is not written."""
        self._require_writable()
        rows = list(notes)
        self._write_all(
            "UNWIND $rows AS r MATCH (t:Table {name: r.table}) "
            "CREATE (:Note {text: r.text, author: r.author, table: r.table, column: ''})-[:ABOUT]->(t)",
            (r for r in rows if not r["column"]),
        )
        self._write_all(
            "UNWIND $rows AS r MATCH (c:Column {key: r.key}) "
            "CREATE (:Note {text: r.text, author: r.author, table: r.table, column: r.column})-[:ABOUT]->(c)",
            ({**r, "key": column_key(r["table"], r["column"])} for r in rows if r["column"]),
        )

    def notes(self, tables: Iterable[str] | None = None) -> list[dict[str, Any]]:
        """Notes people wrote, on tables and on columns, of the given tables or of all: `table`, `column`, `text`,
        `author`. A table's own note comes before its columns'."""
        rows = [
            dict(r)
            for r in self._run(
                "MATCH (n:Note) RETURN n.table AS table, n.column AS column, n.text AS text, n.author AS author"
            )
        ]
        wanted = None if tables is None else set(tables)
        kept = [r for r in rows if wanted is None or r["table"] in wanted]
        return sorted(kept, key=lambda r: (r["table"], r["column"], r["text"]))

    def values_per_column(self) -> dict[tuple[str, str], int]:
        """How many distinct value texts each indexed column has in the graph."""
        rows = self._run(
            "MATCH (c:Column)-[:HAS_VALUE]->(v:Value) RETURN c.table AS table, c.name AS column, count(DISTINCT v) AS n"
        )
        return {(r["table"], r["column"]): r["n"] for r in rows}

    def shared_values(self) -> dict[tuple[tuple[str, str], tuple[str, str]], int]:
        """For two indexed columns in different tables that share a value: how many value texts they share.
        Each pair once, smaller key first; the `MAX_SHARED_PAIRS` pairs that share most."""
        rows = self._run(
            "MATCH (a:Column)-[:HAS_VALUE]->(v:Value)<-[:HAS_VALUE]-(b:Column) "
            "WHERE a.key < b.key AND a.table <> b.table "
            "RETURN a.table AS at, a.name AS ac, b.table AS bt, b.name AS bc, count(DISTINCT v) AS n "
            "ORDER BY n DESC LIMIT $most",
            {"most": MAX_SHARED_PAIRS},
        )
        return {((r["at"], r["ac"]), (r["bt"], r["bc"])): r["n"] for r in rows}

    def joins(self, table: str | None = None, min_confidence: float = 0.0) -> list[dict[str, Any]]:
        """Joins in the graph, declared and inferred, strongest first.

        With `table`, only joins that touch it. A declared join has no
        confidence and is always returned.
        """
        where = "WHERE (a.table = $table OR b.table = $table) " if table is not None else ""
        rows = self._run(
            f"MATCH (a:Column)-[j:JOINS]->(b:Column) {where}"
            "RETURN a.table AS from_table, a.name AS from_column, b.table AS to_table, b.name AS to_column, "
            "j.origin AS origin, j.status AS status, j.evidence AS evidence, j.measured AS measured, "
            "j.shared AS shared, j.overlap_from AS overlap_from, j.overlap_to AS overlap_to, "
            "j.unique_from AS unique_from, j.unique_to AS unique_to, j.cardinality AS cardinality, "
            "j.confidence AS confidence, j.partial AS partial, j.blocked AS blocked",
            {"table": table} if table is not None else {},
        )
        kept = [dict(r) for r in rows if r["origin"] == "declared" or (r["confidence"] or 0) >= min_confidence]
        return sorted(
            kept,
            key=lambda j: (
                j["origin"] != "declared",
                -(j["confidence"] or 0),
                j["from_table"],
                j["from_column"],
                j["to_table"],
                j["to_column"],
            ),
        )

    def search_values(self, words: list[str], limit: int = 40) -> list[str]:
        """Value texts that hold any of `words`, or a word starting with one, best first.

        `words` must be plain lower-case letters and digits: the search has its
        own syntax, and a word is put into it as it is. Anything else is dropped
        here, so a question's punctuation can never be read as search syntax.
        """
        safe = [w for w in words if w.isascii() and w.isalnum() and w.lower() not in ("and", "or", "not")]
        if not safe:
            return []
        # Each word, and anything that starts with it.
        query = " ".join(f"{w} {w}*" for w in safe)
        rows = self._run(
            "MATCH (v:Value) SEARCH v IN (FULLTEXT INDEX value_words FOR $q LIMIT $n) SCORE AS score "
            "RETURN v.text AS text ORDER BY score DESC",
            {"q": query, "n": limit},
        )
        return [r["text"] for r in rows]

    def snapshot_tables(self) -> list[dict[str, Any]]:
        """Each table's fingerprint as recorded by the build."""
        rows = self._run(
            "MATCH (t:Table) RETURN t.name AS name, t.snapshot_rows AS rows, t.checksum AS checksum, "
            "t.signature AS signature ORDER BY t.name"
        )
        return [dict(r) for r in rows]

    def counts(self) -> GraphCounts:
        (row,) = self._run(
            "MATCH (s:Source) "
            "RETURN COUNT { (s)-[:HAS_TABLE]->() } AS tables, "
            "COUNT { (:Table)-[:HAS_COLUMN]->() } AS columns, "
            "COUNT { ()-[j:JOINS]->() WHERE j.origin = 'declared' } AS joins, "
            "COUNT { (:Value) } AS vals, COUNT { ()-[:HAS_VALUE]->() } AS edges, "
            "COUNT { (c:Column) WHERE c.indexed = true } AS indexed, "
            "COUNT { ()-[j:JOINS]->() WHERE j.origin = 'inferred' } AS inferred"
        )
        return GraphCounts(
            tables=row["tables"],
            columns=row["columns"],
            declared_joins=row["joins"],
            values=row["vals"],
            value_edges=row["edges"],
            indexed_columns=row["indexed"],
            inferred_joins=row["inferred"],
        )

    def read_schema(self) -> SchemaInfo:
        """The schema as it was written: the same value `write_schema` was given."""
        source = self.source()
        columns: dict[str, list[ColumnInfo]] = {}
        for r in self._run(
            "MATCH (c:Column) RETURN c.table AS table, c.name AS name, c.data_type AS data_type, "
            "c.native_type AS native_type, c.nullable AS nullable, c.position AS position "
            "ORDER BY c.table, c.position"
        ):
            columns.setdefault(r["table"], []).append(
                ColumnInfo(
                    name=r["name"],
                    data_type=DataType(r["data_type"]),
                    native_type=r["native_type"],
                    nullable=r["nullable"],
                    position=r["position"],
                )
            )
        keys: dict[str, dict[int, list[tuple[int, str, str, str]]]] = {}
        for r in self._run(
            "MATCH (a:Column)-[j:JOINS]->(b:Column) WHERE j.origin = 'declared' "
            "RETURN a.table AS table, j.key AS key, j.part AS part, a.name AS column, "
            "b.table AS ref_table, b.name AS ref_column"
        ):
            keys.setdefault(r["table"], {}).setdefault(r["key"], []).append(
                (r["part"], r["column"], r["ref_table"], r["ref_column"])
            )
        tables = []
        for r in self._run(
            "MATCH (t:Table) RETURN t.name AS name, t.is_view AS is_view, t.row_count AS row_count, "
            "t.row_count_exact AS row_count_exact, t.primary_key AS primary_key ORDER BY t.name"
        ):
            foreign = []
            for _, parts in sorted(keys.get(r["name"], {}).items()):
                parts.sort()
                foreign.append(
                    ForeignKey(
                        columns=tuple(p[1] for p in parts),
                        referenced_table=parts[0][2],
                        referenced_columns=tuple(p[3] for p in parts),
                    )
                )
            tables.append(
                TableInfo(
                    name=r["name"],
                    is_view=r["is_view"],
                    columns=tuple(columns.get(r["name"], ())),
                    primary_key=tuple(r["primary_key"] or ()),
                    foreign_keys=tuple(foreign),
                    row_count=r["row_count"],
                    row_count_exact=r["row_count_exact"],
                )
            )
        return SchemaInfo(
            database_type=DatabaseType(source["database_type"]),
            database=source["database"],
            tables=tuple(tables),
        )
