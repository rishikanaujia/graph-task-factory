"""SQLite connector.

Exists first for the engine's own tests, which need a source database with no
server, network or container (docs/TDD.md, section 11). It is also a real
connector for a database that is a single file.

The file is opened read-only through SQLite's URI form, so a write is refused
by SQLite itself and not merely avoided by this code.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from pathlib import Path

from graph_task_factory.engine.connectors.base import Connector, held_to_size, scrub
from graph_task_factory.engine.errors import ConnectorError, Failure
from graph_task_factory.engine.models import (
    ColumnInfo,
    ColumnProfile,
    ConnectionSettings,
    DatabaseType,
    DataType,
    DistinctValues,
    ForeignKey,
    Overlap,
    QueryResult,
    SchemaInfo,
    TableInfo,
    ValueCount,
    WriteAccess,
)

# SQLite calls its progress handler every this many virtual-machine steps. Small
# enough that a runaway query is stopped within about a second of its limit.
_PROGRESS_STEPS = 10_000


def _data_type(declared: str) -> DataType:
    """SQLite's own rules for a declared type's affinity, mapped to a DataType.

    SQLite accepts any text as a type, so this follows the order its
    documentation gives for deciding affinity, with dates and booleans picked
    out first because SQLite would otherwise call them numbers.
    """
    t = declared.upper()
    if "BOOL" in t:
        return DataType.BOOLEAN
    if "DATETIME" in t or "TIMESTAMP" in t:
        return DataType.DATETIME
    if "DATE" in t:
        return DataType.DATE
    if "INT" in t:
        return DataType.INTEGER
    if "CHAR" in t or "CLOB" in t or "TEXT" in t:
        return DataType.TEXT
    if "BLOB" in t:
        return DataType.BINARY
    if "REAL" in t or "FLOA" in t or "DOUB" in t or "NUMERIC" in t or "DECIMAL" in t:
        return DataType.NUMBER
    return DataType.OTHER


def _quote(name: str) -> str:
    """A name as an SQLite identifier. A double quote inside it is doubled."""
    return '"' + name.replace('"', '""') + '"'


class SQLiteConnector(Connector):
    def __init__(self, settings: ConnectionSettings) -> None:
        super().__init__(settings)
        path = Path(settings.database)
        if not path.is_file():
            # mode=ro would say the same, less clearly; and without it SQLite
            # would create the file, which a read-only product must never do.
            raise ConnectorError(f"No SQLite database file at {path}", Failure.NOT_FOUND)
        try:
            self._conn: sqlite3.Connection | None = sqlite3.connect(
                f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=settings.connect_timeout_sec
            )
        except sqlite3.Error as e:
            raise ConnectorError(f"Could not open {path}: {scrub(str(e), settings)}") from e

    # -- helpers
    def _query(self, sql: str, params: tuple = ()) -> list[tuple]:
        """Run one read with the time limit. SQLite has no statement timeout of
        its own, so the limit is a progress handler that interrupts the query."""
        if self._conn is None:
            raise ConnectorError("The connection is closed")
        deadline = time.monotonic() + self.settings.query_timeout_sec
        self._conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, _PROGRESS_STEPS)
        try:
            self.queries_sent += 1
            return self._conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError as e:
            if "interrupted" in str(e):
                raise ConnectorError(
                    f"Query stopped after {self.settings.query_timeout_sec} s", Failure.TOO_LONG
                ) from e
            raise ConnectorError(f"Query failed: {scrub(str(e), self.settings)}") from e
        except sqlite3.Error as e:
            raise ConnectorError(f"Query failed: {scrub(str(e), self.settings)}") from e
        finally:
            self._conn.set_progress_handler(None, 0)

    def _objects(self) -> list[tuple[str, bool]]:
        rows = self._query(
            "SELECT name, type FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        return [(name, kind == "view") for name, kind in rows]

    # -- interface
    def read_schema(self) -> SchemaInfo:
        tables = []
        for name, is_view in self._objects():
            # PRAGMA arguments cannot be bound; the name comes from sqlite_master
            # and is quoted as an identifier.
            info = self._query(f"PRAGMA table_info({_quote(name)})")
            columns = tuple(
                ColumnInfo(
                    name=col_name,
                    data_type=_data_type(declared or ""),
                    native_type=declared or "",
                    nullable=not notnull,
                    position=cid + 1,
                )
                for cid, col_name, declared, notnull, _default, _pk in info
            )
            # table_info's last field is the column's 1-based place in the
            # primary key, 0 when it is not part of it.
            primary_key = tuple(c[1] for c in sorted((c for c in info if c[5]), key=lambda c: c[5]))
            keys: dict[int, list[tuple[int, str, str, str | None]]] = {}
            for fk_id, seq, ref_table, col, ref_col, *_ in self._query(f"PRAGMA foreign_key_list({_quote(name)})"):
                keys.setdefault(fk_id, []).append((seq, ref_table, col, ref_col))
            foreign_keys = []
            for parts in keys.values():
                parts.sort()
                # SQLite leaves the referenced column empty when the key points
                # at the other table's primary key without naming it.
                ref_cols = tuple(p[3] for p in parts if p[3] is not None)
                foreign_keys.append(
                    ForeignKey(
                        columns=tuple(p[2] for p in parts),
                        referenced_table=parts[0][1],
                        referenced_columns=ref_cols,
                    )
                )
            tables.append(
                TableInfo(
                    name=name,
                    is_view=is_view,
                    columns=columns,
                    primary_key=primary_key,
                    foreign_keys=tuple(foreign_keys),
                    # SQLite keeps no row counts, so each is counted. Files this
                    # connector is meant for are small enough for that.
                    row_count=self._count(name),
                    row_count_exact=True,
                )
            )
        schema = SchemaInfo(database_type=DatabaseType.SQLITE, database=self.settings.database, tables=tuple(tables))
        self._remember(schema)
        return schema

    def _count(self, table: str) -> int:
        # The table name is an identifier, which cannot be a bound parameter. It
        # is one this connector read from the database, quoted as an identifier.
        return int(self._query(f"SELECT COUNT(*) FROM {_quote(table)}")[0][0])  # noqa: S608

    def count_rows(self, table: str) -> int:
        self._check(table)
        return self._count(table)

    @staticmethod
    def _source(table: str, columns: list[str], sample_rows: int | None) -> str:
        """What to read from: the table, or its first `sample_rows` rows."""
        if sample_rows is None:
            return _quote(table)
        cols = ", ".join(_quote(c) for c in columns)
        return f"(SELECT {cols} FROM {_quote(table)} LIMIT {int(sample_rows)})"  # noqa: S608

    def profile_table(self, table: str, columns: list[str], sample_rows: int | None = None) -> list[ColumnProfile]:
        self._check(table, columns)
        if not columns:
            return []
        parts = ["COUNT(*)"]
        for c in columns:
            q = _quote(c)
            parts += [f"COUNT({q})", f"COUNT(DISTINCT {q})", f"MAX(LENGTH({q}))", f"AVG(LENGTH({q}))"]
        # Names are checked against the schema above and quoted as identifiers.
        row = self._query(f"SELECT {', '.join(parts)} FROM {self._source(table, columns, sample_rows)}")[0]  # noqa: S608
        rows = int(row[0])
        return [
            ColumnProfile(
                column=c,
                rows=rows,
                non_null=int(row[1 + 4 * i]),
                distinct=int(row[2 + 4 * i]),
                max_length=None if row[3 + 4 * i] is None else int(row[3 + 4 * i]),
                avg_length=None if row[4 + 4 * i] is None else float(row[4 + 4 * i]),
                sampled=sample_rows is not None and rows >= sample_rows,
            )
            for i, c in enumerate(columns)
        ]

    def distinct_values(self, table: str, column: str, limit: int, sample_rows: int | None = None) -> DistinctValues:
        self._check(table, [column])
        q = _quote(column)
        rows = self._query(
            f"SELECT CAST({q} AS TEXT), COUNT(*) FROM {self._source(table, [column], sample_rows)} "  # noqa: S608
            f"WHERE {q} IS NOT NULL GROUP BY {q} ORDER BY COUNT(*) DESC, {q} LIMIT ?",
            (limit + 1,),
        )
        sampled = sample_rows is not None and self._count(table) > sample_rows
        return DistinctValues(
            values=tuple(ValueCount(value=v, rows=int(n)) for v, n in rows[:limit]),
            truncated=len(rows) > limit,
            sampled=sampled,
        )

    def overlap(self, table_a: str, column_a: str, table_b: str, column_b: str, sample: int) -> Overlap:
        self._check(table_a, [column_a])
        self._check(table_b, [column_b])
        ta, ca, tb, cb = _quote(table_a), _quote(column_a), _quote(table_b), _quote(column_b)

        def side(t1: str, c1: str, t2: str, c2: str) -> tuple[int, int]:
            # Values are compared as text, so a number column and a text column
            # holding the same codes are seen to match.
            sample_of = f"SELECT DISTINCT CAST({c1} AS TEXT) AS v FROM {t1} WHERE {c1} IS NOT NULL LIMIT ?"  # noqa: S608
            other = f"SELECT DISTINCT CAST({c2} AS TEXT) AS v FROM {t2} WHERE {c2} IS NOT NULL"  # noqa: S608
            row = self._query(
                f"SELECT COUNT(*), COUNT(o.v) FROM ({sample_of}) AS x LEFT JOIN ({other}) AS o ON o.v = x.v",  # noqa: S608
                (sample,),
            )[0]
            return int(row[0]), int(row[1])

        looked_a, found_a = side(ta, ca, tb, cb)
        looked_b, found_b = side(tb, cb, ta, ca)
        return Overlap(
            looked_a=looked_a,
            found_a_in_b=found_a,
            looked_b=looked_b,
            found_b_in_a=found_b,
            # A side that filled its sample may hold more values than were looked at.
            sampled=looked_a >= sample or looked_b >= sample,
        )

    def sample_values(self, table: str, column: str, limit: int) -> list[str]:
        self._check(table, [column])
        q = _quote(column)
        rows = self._query(
            f"SELECT CAST({q} AS TEXT) FROM {_quote(table)} WHERE {q} IS NOT NULL LIMIT ?",  # noqa: S608
            (limit,),
        )
        return [r[0] for r in rows]

    def checksum_table(self, table: str) -> str | None:
        """SQLite has no table checksum, so one is made here: a hash of each row,
        added together so that the order rows come back in does not matter."""
        self._check(table)
        total = 0
        for row in self._query(f"SELECT * FROM {_quote(table)}"):  # noqa: S608
            total = (total + int.from_bytes(hashlib.sha256(repr(row).encode()).digest(), "big")) % (1 << 256)
        return f"{total:064x}"

    def explain(self, sql: str) -> None:
        self._query("EXPLAIN QUERY PLAN " + sql.strip().rstrip(";").strip())

    def run(self, sql: str, max_rows: int) -> QueryResult:
        if self._conn is None:
            raise ConnectorError("The connection is closed")
        deadline = time.monotonic() + self.settings.query_timeout_sec
        self._conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, _PROGRESS_STEPS)
        try:
            self.queries_sent += 1
            cursor = self._conn.execute(sql.strip().rstrip(";").strip())
            columns = tuple(d[0] for d in cursor.description or ())
            rows = cursor.fetchmany(max_rows + 1)
        except sqlite3.OperationalError as e:
            if "interrupted" in str(e):
                raise ConnectorError(
                    f"Query stopped after {self.settings.query_timeout_sec} s", Failure.TOO_LONG
                ) from e
            raise ConnectorError(f"Query failed: {scrub(str(e), self.settings)}") from e
        except sqlite3.Error as e:
            raise ConnectorError(f"Query failed: {scrub(str(e), self.settings)}") from e
        finally:
            self._conn.set_progress_handler(None, 0)
        return held_to_size(
            QueryResult(columns=columns, rows=tuple(tuple(r) for r in rows[:max_rows]), truncated=len(rows) > max_rows)
        )

    def write_access(self) -> WriteAccess:
        # SQLite has no accounts. What can be said is whether this process could
        # change the file, had it not been opened read-only.
        if os.access(self.settings.database, os.W_OK):
            return WriteAccess(can_write=True, reason="The file can be written by the account this runs as")
        return WriteAccess(can_write=False, reason="The file cannot be written by the account this runs as")

    def is_encrypted(self) -> bool | None:
        # A file on this machine: there is no connection to encrypt.
        return None

    def server_version(self) -> str:
        return str(self._query("SELECT sqlite_version()")[0][0])

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
