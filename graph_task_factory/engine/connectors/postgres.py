"""PostgreSQL connector.

Reads one schema of a database (`public` unless the connection names another)
from the system catalogs, in three queries however many tables there are. The
catalogs are used and not `information_schema`, which leaves out materialized
views and does not say which columns a foreign key points at.

Three things are set on every connection as it is opened, and checked; opening
fails if any did not take (fail closed):

- `default_transaction_read_only`, so PostgreSQL itself refuses a write;
- `statement_timeout`, so PostgreSQL itself stops a statement that runs too long;
- `search_path` is the one schema, so that SQL a model writes with bare table
  names reads the tables that were described to it and no others.

They are committed when set: a session setting made inside a transaction is
undone if that transaction is rolled back, and a pooled connection is rolled
back whenever it is handed back.

The connection is encrypted or plain as the settings say, never whichever the
driver would have chosen: `sslmode` is `require` or `disable`. The server's
certificate is not checked.

None of this replaces a database account that can only read: a function called
from a SELECT can still have side effects the session setting does not see.

PostgreSQL folds a name written without quotes to lower case. A table created
with a quoted mixed-case name can be read here, but SQL a model writes for it
must quote the name; that is left to the model and to the scope check.
"""

from __future__ import annotations

import os
import re
import socket
import threading
from collections import defaultdict

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import SQLAlchemyError

from graph_task_factory.engine.connectors.base import Connector, held_to_size, on_a_value, scrub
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

_DEFAULT_PORT = 5432
DEFAULT_SCHEMA = "public"
# pg_class.relkind: ordinary and partitioned tables, foreign tables; views and materialized views.
_TABLE_KINDS = ("r", "p", "f")
_VIEW_KINDS = ("v", "m")

# pg_type.typname -> DataType. A type not listed is OTHER.
_TYPES: dict[str, DataType] = {
    # uuid is text here: it is an identifier, and is profiled and joined on as one.
    **dict.fromkeys(("varchar", "bpchar", "text", "name", "citext", "uuid"), DataType.TEXT),
    **dict.fromkeys(("int2", "int4", "int8"), DataType.INTEGER),
    **dict.fromkeys(("numeric", "float4", "float8", "money"), DataType.NUMBER),
    **dict.fromkeys(("timestamp", "timestamptz"), DataType.DATETIME),
    "bool": DataType.BOOLEAN,
    "date": DataType.DATE,
    "bytea": DataType.BINARY,
}


def data_type(type_name: str, type_kind: str) -> DataType:
    """A PostgreSQL column's DataType, from `pg_type.typname` and `typtype`. An enum is text."""
    if type_kind == "e":
        return DataType.TEXT
    return _TYPES.get(type_name.lower(), DataType.OTHER)


# SQLSTATE -> why. https://www.postgresql.org/docs/current/errcodes-appendix.html
_STATES: dict[str, Failure] = {
    "28P01": Failure.SIGN_IN_REFUSED,  # wrong password
    "28000": Failure.SIGN_IN_REFUSED,  # no such role, or the server's rules do not let it in
    "3D000": Failure.NOT_FOUND,  # no such database
    "57014": Failure.TOO_LONG,  # stopped by statement_timeout
}
# A failure while connecting reaches the driver without a SQLSTATE, as libpq's
# sentence only, so it is placed by words in it (a wrong password among them:
# found by trying it). These are libpq's and psycopg's wordings on Linux and
# macOS; a sentence that fits none stays OTHER and is still shown.
_WORDS: tuple[tuple[Failure, re.Pattern[str]], ...] = (
    (
        Failure.NAME_NOT_FOUND,
        re.compile(r"could not translate host name|failed to resolve host|name or service not known|nodename nor"),
    ),
    (Failure.NOT_ENCRYPTED, re.compile(r"does not support ssl|ssl is not enabled")),
    (
        Failure.NO_ANSWER,
        re.compile(r"connection refused|timeout expired|timed out|no route to host|network is unreachable"),
    ),
    (
        Failure.SIGN_IN_REFUSED,
        re.compile(r"authentication failed|no pg_hba\.conf entry|role \S+ does not exist"),
    ),
    (Failure.NOT_FOUND, re.compile(r"database \S+ does not exist")),
)


# The class of SQLSTATE for a failure on a value in the data: a text that is not a number, a date out
# of range, a division by zero, a pattern that is not one. Such a message quotes the value.
_DATA_EXCEPTION = "22"


def failure(sqlstate: str | None, message: str) -> Failure:
    """Why PostgreSQL or its client library refused, from the SQLSTATE where there is one."""
    if sqlstate in _STATES:
        return _STATES[sqlstate]
    lowered = message.lower()
    for kind, words in _WORDS:
        if words.search(lowered):
            return kind
    return Failure.OTHER


# What the client library says of a connection that failed, beyond why: the address a name resolved to,
# and the first byte of whatever answered that was not PostgreSQL. A connection test is shown to whoever
# asked for it, and a person may name any host: neither is theirs to learn.
_WHERE = re.compile(r'connection to server (?:at|on socket) "[^"]*"(?: \([^)]*\))?, port \d+ failed: ')
_WHAT_ANSWERED = re.compile(r"(received invalid response to \w+ negotiation|but received)[: ].*$")


def _plainly(reason: str) -> str:
    """A failure to connect, without the address that was reached or the byte that came back."""
    reason = _WHERE.sub("", reason)
    return _WHAT_ANSWERED.sub("what answered there is not a PostgreSQL server", reason)


# Seconds past the statement's own time limit before the connection is cut from this side.
WATCHDOG_MARGIN_SECONDS = 15


class _Watchdog:
    """Cuts a connection's socket if a query has not ended after `seconds`.

    Shutting a socket down from another thread makes the read the driver is
    blocked in return at once, as if the server had closed it. Nothing is
    closed under the driver: it sees the end of the connection and fails.
    """

    def __init__(self, conn: object, seconds: float) -> None:
        self.cut = False
        self._timer = threading.Timer(seconds, self._cut, args=(conn,))
        self._timer.daemon = True
        self._timer.start()

    def _cut(self, conn: object) -> None:
        try:
            fileno = conn.connection.dbapi_connection.fileno()  # type: ignore[attr-defined]
            cut_socket(fileno)
            self.cut = True
        except (AttributeError, OSError):
            pass

    def stop(self) -> None:
        self._timer.cancel()


def cut_socket(fileno: int) -> None:
    """Shut down the socket behind a file descriptor, both ways, without closing the descriptor."""
    held = socket.socket(fileno=os.dup(fileno))
    try:
        held.shutdown(socket.SHUT_RDWR)
    finally:
        held.close()


_A_QUERY = re.compile(r"[\s(]*(select|with|table|values)\b", re.IGNORECASE)


def _statement(sql: str) -> str:
    """One statement's text, without a closing semicolon."""
    return sql.strip().rstrip(";").strip()


def _ident(name: str) -> str:
    """A name as a PostgreSQL identifier. A double quote inside it is doubled, so it cannot end its own quoting."""
    return '"' + name.replace('"', '""') + '"'


def _quote(name: str) -> str:
    """`_ident` for use inside `sqlalchemy.text`, which would read `:word` inside a name as a parameter to bind."""
    return _ident(name).replace(":", "\\:")


class PostgresConnector(Connector):
    def __init__(self, settings: ConnectionSettings) -> None:
        super().__init__(settings)
        if not settings.database:
            raise ConnectorError("A PostgreSQL connection needs a database name")
        self._schema = settings.schema_name or DEFAULT_SCHEMA
        self._views: set[str] = set()
        # URL.create keeps each field apart: a host or database name from a user
        # cannot add driver options or change another field.
        url = URL.create(
            "postgresql+psycopg",
            username=settings.user,
            password=settings.password.get_secret_value(),
            host=settings.host or "127.0.0.1",
            port=settings.port or _DEFAULT_PORT,
            database=settings.database,
        )
        self._engine: Engine | None = create_engine(
            url,
            connect_args={
                "connect_timeout": settings.connect_timeout_sec,
                # Said both ways. Left unsaid, libpq tries an encrypted connection
                # and quietly settles for a plain one.
                "sslmode": "require" if settings.encrypted else "disable",
            },
            pool_size=1,
            max_overflow=0,
            pool_pre_ping=True,
        )
        timeout_ms = settings.query_timeout_sec * 1000
        search_path = _ident(self._schema)

        @event.listens_for(self._engine, "connect")
        def _guard(dbapi_connection, _record) -> None:  # noqa: ANN001
            # Runs for every new connection. An error here stops the connection
            # being used at all, which is the intent.
            with dbapi_connection.cursor() as cursor:
                cursor.execute("SELECT set_config('default_transaction_read_only', 'on', false)")
                cursor.execute("SELECT set_config('statement_timeout', %s, false)", (str(timeout_ms),))
                cursor.execute("SELECT set_config('search_path', %s, false)", (search_path,))
                # A backslash in a text value is a backslash, as the parser reads it. With this off, a
                # server would end a text where the parser saw it go on, and run what the checks took for text.
                cursor.execute("SELECT set_config('standard_conforming_strings', 'on', false)")
            dbapi_connection.commit()
            with dbapi_connection.cursor() as cursor:
                cursor.execute(
                    "SELECT current_setting('transaction_read_only'), current_setting('statement_timeout'), "
                    "current_setting('search_path')"
                )
                read_only, timeout, path = cursor.fetchone()
            dbapi_connection.commit()
            if read_only != "on" or timeout in ("0", "") or path != search_path:
                raise ConnectorError("PostgreSQL did not keep the read-only, time-limit or schema setting")

        try:
            found = self._rows("SELECT 1 FROM pg_namespace WHERE nspname = :s", s=self._schema)
        except ConnectorError:
            self.close()
            raise
        if not found:
            self.close()
            raise ConnectorError(
                f"PostgreSQL: no schema named {self._schema!r} in database {settings.database!r}", Failure.NOT_FOUND
            )

    # -- helpers
    def _fail(self, e: Exception) -> ConnectorError:
        orig = getattr(e, "orig", None)
        state = getattr(orig, "sqlstate", None)
        if isinstance(state, str) and state.startswith(_DATA_EXCEPTION):
            # Class 22, "data exception": the message quotes the value. Only its code is passed on.
            return ConnectorError(f"PostgreSQL: {on_a_value(f'SQLSTATE {state}')}", Failure.OTHER)
        reason = _plainly(scrub(str(orig or e), self.settings))
        return ConnectorError(f"PostgreSQL: {reason}", failure(state, reason))

    def _rows(self, sql: str, **params: object) -> list[tuple]:
        if self._engine is None:
            raise ConnectorError("The connection is closed")
        try:
            self.queries_sent += 1
            with self._engine.connect() as conn:
                return [tuple(r) for r in conn.execute(text(sql), params)]
        except SQLAlchemyError as e:
            raise self._fail(e) from e

    def _table(self, table: str) -> str:
        """A table as it is written in a query: always with its schema."""
        return f"{_quote(self._schema)}.{_quote(table)}"

    # -- interface
    def read_schema(self) -> SchemaInfo:
        kinds = list(_TABLE_KINDS + _VIEW_KINDS)
        table_rows = self._rows(
            "SELECT c.relname, c.relkind, c.reltuples FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :s AND c.relkind = ANY(:kinds) ORDER BY c.relname",
            s=self._schema,
            kinds=kinds,
        )
        column_rows = self._rows(
            "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), t.typname, t.typtype, a.attnotnull "
            "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_type t ON t.oid = a.atttypid "
            "WHERE n.nspname = :s AND c.relkind = ANY(:kinds) AND a.attnum > 0 AND NOT a.attisdropped "
            "ORDER BY c.relname, a.attnum",
            s=self._schema,
            kinds=kinds,
        )
        # A foreign key that points into another schema is left out: its table is not in what this connector reads.
        key_rows = self._rows(
            "SELECT c.relname, con.conname, con.contype, a.attname, fc.relname, fa.attname "
            "FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord) "
            "JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum "
            "LEFT JOIN pg_class fc ON fc.oid = con.confrelid AND fc.relnamespace = c.relnamespace "
            "LEFT JOIN pg_attribute fa ON fa.attrelid = fc.oid AND fa.attnum = con.confkey[k.ord] "
            "WHERE n.nspname = :s AND con.contype IN ('p', 'f') ORDER BY c.relname, con.conname, k.ord",
            s=self._schema,
        )

        columns: dict[str, list[ColumnInfo]] = defaultdict(list)
        for table, name, shown, type_name, type_kind, not_null in column_rows:
            columns[table].append(
                ColumnInfo(
                    name=name,
                    data_type=data_type(type_name, type_kind),
                    native_type=shown,
                    nullable=not not_null,
                    # Counted here, not taken from attnum, which keeps gaps where columns were dropped.
                    position=len(columns[table]) + 1,
                )
            )
        primary: dict[str, list[str]] = defaultdict(list)
        foreign: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
        for table, constraint, kind, column, ref_table, ref_column in key_rows:
            if kind == "p":
                primary[table].append(column)
            elif ref_table is not None and ref_column is not None:
                foreign[(table, constraint)].append((column, ref_table, ref_column))

        tables = []
        self._views = set()
        for name, kind, estimate in table_rows:
            is_view = kind in _VIEW_KINDS
            if is_view:
                self._views.add(name)
            tables.append(
                TableInfo(
                    name=name,
                    is_view=is_view,
                    columns=tuple(columns.get(name, ())),
                    primary_key=tuple(primary.get(name, ())),
                    foreign_keys=tuple(
                        ForeignKey(
                            columns=tuple(p[0] for p in parts),
                            referenced_table=parts[0][1],
                            referenced_columns=tuple(p[2] for p in parts),
                        )
                        for (table, _), parts in foreign.items()
                        if table == name
                    ),
                    # PostgreSQL's figure is the planner's estimate, and is negative
                    # for a table that has never been analysed. `count_rows` is exact.
                    row_count=None if is_view or estimate is None or estimate < 0 else int(estimate),
                    row_count_exact=False,
                )
            )
        schema = SchemaInfo(
            database_type=DatabaseType.POSTGRESQL, database=self.settings.database, tables=tuple(tables)
        )
        self._remember(schema)
        return schema

    # In everything below, table and column names are identifiers, which cannot
    # be bound parameters. Each is checked against the schema this connector
    # read (`_check`) and quoted as an identifier; values are always bound.
    # Values are cast to text wherever they are compared or measured: some
    # types (json, for one) cannot be compared at all as they are.

    def count_rows(self, table: str) -> int:
        self._check(table)
        return int(self._rows(f"SELECT COUNT(*) FROM {self._table(table)}")[0][0])  # noqa: S608

    def _source(self, table: str, columns: list[str], sample_rows: int | None) -> str:
        """What to read from: the table, or its first `sample_rows` rows."""
        if sample_rows is None:
            return self._table(table)
        cols = ", ".join(_quote(c) for c in columns)
        return f"(SELECT {cols} FROM {self._table(table)} LIMIT {int(sample_rows)}) AS s"  # noqa: S608

    def profile_table(self, table: str, columns: list[str], sample_rows: int | None = None) -> list[ColumnProfile]:
        self._check(table, columns)
        if not columns:
            return []
        parts = ["COUNT(*)"]
        for c in columns:
            q = f"CAST({_quote(c)} AS TEXT)"
            parts += [f"COUNT({q})", f"COUNT(DISTINCT {q})", f"MAX(CHAR_LENGTH({q}))", f"AVG(CHAR_LENGTH({q}))"]
        row = self._rows(f"SELECT {', '.join(parts)} FROM {self._source(table, columns, sample_rows)}")[0]  # noqa: S608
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
        # Text is compared exactly in PostgreSQL, so 'West' and 'WEST' stay apart
        # without more being done. "C" order makes the result the same on every server.
        rows = self._rows(
            f"SELECT v, COUNT(*) AS n FROM (SELECT CAST({q} AS TEXT) AS v "  # noqa: S608
            f"FROM {self._source(table, [column], sample_rows)}) AS x WHERE v IS NOT NULL "
            f'GROUP BY v ORDER BY n DESC, v COLLATE "C" LIMIT :limit',
            limit=limit + 1,
        )
        sampled = False
        if sample_rows is not None:
            sampled = self.count_rows(table) > sample_rows
        return DistinctValues(
            values=tuple(ValueCount(value=str(v), rows=int(n)) for v, n in rows[:limit]),
            truncated=len(rows) > limit,
            sampled=sampled,
        )

    def overlap(self, table_a: str, column_a: str, table_b: str, column_b: str, sample: int) -> Overlap:
        self._check(table_a, [column_a])
        self._check(table_b, [column_b])
        ta, ca, tb, cb = self._table(table_a), _quote(column_a), self._table(table_b), _quote(column_b)

        def side(t1: str, c1: str, t2: str, c2: str) -> str:
            # Compared as text, so a number column and a text column holding the
            # same codes are seen to match; joined to the other side's distinct
            # values, which is one pass over each table.
            sample_of = f"SELECT DISTINCT CAST({c1} AS TEXT) AS v FROM {t1} WHERE {c1} IS NOT NULL LIMIT :n"  # noqa: S608
            other = f"SELECT DISTINCT CAST({c2} AS TEXT) AS v FROM {t2} WHERE {c2} IS NOT NULL"  # noqa: S608
            return (
                f"SELECT COUNT(*) AS looked, COUNT(o.v) AS found "  # noqa: S608
                f"FROM ({sample_of}) AS x LEFT JOIN ({other}) AS o ON o.v = x.v"
            )

        rows = self._rows(
            f"SELECT a.looked, a.found, b.looked, b.found FROM ({side(ta, ca, tb, cb)}) AS a, "  # noqa: S608
            f"({side(tb, cb, ta, ca)}) AS b",
            n=sample,
        )
        looked_a, found_a, looked_b, found_b = (int(v) for v in rows[0])
        return Overlap(
            looked_a=looked_a,
            found_a_in_b=found_a,
            looked_b=looked_b,
            found_b_in_a=found_b,
            sampled=looked_a >= sample or looked_b >= sample,
        )

    def sample_values(self, table: str, column: str, limit: int) -> list[str]:
        self._check(table, [column])
        q = _quote(column)
        rows = self._rows(
            f"SELECT CAST({q} AS TEXT) FROM {self._table(table)} WHERE {q} IS NOT NULL LIMIT :limit",  # noqa: S608
            limit=limit,
        )
        return [str(r[0]) for r in rows]

    def checksum_table(self, table: str) -> str | None:
        """The row count and the sum of a hash of every row, which does not depend on the order rows come in.

        PostgreSQL has no checksum of a table. This reads every row. None for a
        view, as for MySQL: a view's contents are its tables'.
        """
        self._check(table)
        if table in self._views:
            return None
        rows = self._rows(
            "SELECT COUNT(*), COALESCE(SUM(hashtextextended(CAST(t AS TEXT), 0)::numeric), 0) "  # noqa: S608
            f"FROM {self._table(table)} AS t"
        )
        return f"{rows[0][0]}:{rows[0][1]}"

    def _driver(self, sql: str, max_rows: int | None, stream: bool = False) -> tuple[tuple[str, ...], list]:
        if self._engine is None:
            raise ConnectorError("The connection is closed")
        watch: _Watchdog | None = None
        try:
            self.queries_sent += 1
            with self._engine.connect() as conn:
                # exec_driver_sql sends the text as it is, so a colon in a model's
                # SQL is not read as a parameter; a percent sign is doubled because
                # the driver would read it as one.
                if stream:
                    # Rows are asked for as they are read, not all received before the first is kept:
                    # a query that returns millions would otherwise fill this process's memory with
                    # them before the limit on rows was ever applied.
                    conn = conn.execution_options(stream_results=True)
                # The server stops a statement at its time limit. A server that does not keep to it, or
                # stops answering, would hold this worker without end: past the limit and a margin, the
                # connection is cut from here, and the query fails as one that took too long.
                watch = _Watchdog(conn, self.settings.query_timeout_sec + WATCHDOG_MARGIN_SECONDS)
                try:
                    result = conn.exec_driver_sql(sql.replace("%", "%%"))
                    columns = tuple(result.keys())
                    rows = result.fetchall() if max_rows is None else result.fetchmany(max_rows + 1)
                    result.close()
                finally:
                    watch.stop()
                if watch.cut:
                    raise ConnectorError("PostgreSQL: the server stopped answering", Failure.TOO_LONG)
                return columns, rows
        except SQLAlchemyError as e:
            if watch is not None and watch.cut:
                raise ConnectorError("PostgreSQL: the server stopped answering", Failure.TOO_LONG) from e
            raise self._fail(e) from e

    def explain(self, sql: str) -> None:
        self._driver("EXPLAIN " + _statement(sql), None)

    def run(self, sql: str, max_rows: int) -> QueryResult:
        statement = _statement(sql)
        # PostgreSQL reads rows a few at a time only for a query. Anything else sent here is refused by the
        # read-only session, as before, and has no rows to speak of.
        columns, rows = self._driver(statement, max_rows, stream=bool(_A_QUERY.match(statement)))
        return held_to_size(
            QueryResult(columns=columns, rows=tuple(tuple(r) for r in rows[:max_rows]), truncated=len(rows) > max_rows)
        )

    def write_access(self) -> WriteAccess:
        # has_*_privilege counts what the account holds itself, through roles it
        # inherits, and as an owner. Views are counted with tables: one can be
        # written through. Other schemas of the database are not looked at.
        kinds = list(_TABLE_KINDS + ("v",))
        in_schema = (
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :s AND c.relkind = ANY(:kinds)"
        )
        ((superuser, can_create, total, changeable),) = self._rows(
            "SELECT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user), "  # noqa: S608
            "has_schema_privilege(current_user, :s, 'CREATE'), "
            f"(SELECT count(*) {in_schema}), "
            f"(SELECT count(*) {in_schema} AND (has_any_column_privilege(c.oid, 'INSERT, UPDATE') "
            "OR has_table_privilege(c.oid, 'DELETE, TRUNCATE')))",
            s=self._schema,
            kinds=kinds,
        )
        if superuser:
            return WriteAccess(can_write=True, reason="The account is a superuser")
        if can_create:
            return WriteAccess(can_write=True, reason=f"The account can create tables in schema {self._schema}")
        if changeable:
            return WriteAccess(
                can_write=True,
                reason=f"The account can change the rows of {changeable} of the {total} tables and views "
                f"in schema {self._schema}",
            )
        return WriteAccess(
            can_write=False,
            reason=f"The account cannot create in schema {self._schema} or change any of its {total} tables and "
            "views. Other schemas were not looked at",
        )

    def is_encrypted(self) -> bool | None:
        rows = self._rows("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()")
        return bool(rows[0][0]) if rows else None

    def server_version(self) -> str:
        return str(self._rows("SELECT current_setting('server_version')")[0][0])

    def close(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
