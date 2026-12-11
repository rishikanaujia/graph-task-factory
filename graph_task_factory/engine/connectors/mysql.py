"""MySQL connector.

Reads the schema from `information_schema`, in three queries however many
tables there are.

Two guards are set on every connection as it is opened, and opening fails if
either cannot be set (fail closed):

- the session is made read-only, so MySQL itself refuses a write;
- `MAX_EXECUTION_TIME` is set, so MySQL itself stops a SELECT that runs too long.

The connection is encrypted or plain as the settings say, never whichever the
driver would have chosen, and what MySQL reports is checked after connecting.
The server's certificate is not checked.

Neither replaces a database account that can only read: a function called from
a SELECT can still have side effects the session setting does not see.
"""

from __future__ import annotations

import re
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

_DEFAULT_PORT = 3306

# information_schema.columns.data_type -> DataType. A type not listed is OTHER.
_TYPES: dict[str, DataType] = {
    **dict.fromkeys(("char", "varchar", "tinytext", "text", "mediumtext", "longtext", "enum", "set"), DataType.TEXT),
    **dict.fromkeys(("tinyint", "smallint", "mediumint", "int", "bigint", "year"), DataType.INTEGER),
    **dict.fromkeys(("decimal", "numeric", "float", "double"), DataType.NUMBER),
    **dict.fromkeys(("datetime", "timestamp"), DataType.DATETIME),
    **dict.fromkeys(("binary", "varbinary", "tinyblob", "blob", "mediumblob", "longblob", "bit"), DataType.BINARY),
    "date": DataType.DATE,
}


def data_type(native: str, column_type: str) -> DataType:
    """A MySQL column's DataType. `tinyint(1)` is how MySQL stores BOOLEAN."""
    if native.lower() == "tinyint" and column_type.lower().startswith("tinyint(1)"):
        return DataType.BOOLEAN
    return _TYPES.get(native.lower(), DataType.OTHER)


# MySQL's and the client's error numbers -> why.
# https://dev.mysql.com/doc/mysql-errors/8.0/en/
_ERRORS: dict[int, Failure] = {
    1045: Failure.SIGN_IN_REFUSED,  # access denied for the account
    1044: Failure.NOT_FOUND,  # the account may not use this database
    1049: Failure.NOT_FOUND,  # unknown database
    3024: Failure.TOO_LONG,  # stopped by MAX_EXECUTION_TIME
    2013: Failure.NO_ANSWER,  # lost connection during a query
    2026: Failure.NOT_ENCRYPTED,  # encryption was required and the server has none
}
_CANNOT_CONNECT = 2003
# 2003 covers a name that does not resolve as well as a server that does not
# answer; the operating system's sentence inside it tells them apart.
_NAME_WORDS = ("name or service not known", "nodename nor", "name resolution", "getaddrinfo")


# MySQL's errors for a failure on a value in the data, each of which quotes the value: out of range
# (1264), truncated or incorrect value (1265, 1292, 1366), a division by zero (1365), data too long
# (1406), an incorrect value for a function (1411), a text that is not valid in its character set
# (1300), a number out of range in an expression (1690), invalid JSON text (3140, 3141).
_ON_A_VALUE = frozenset({1264, 1265, 1292, 1300, 1365, 1366, 1406, 1411, 1690, 3140, 3141})


# What the driver says when what answered was not MySQL: it quotes a byte of the answer. A person may
# name any host for a connection test; what is listening there is not theirs to learn from it.
_NOT_MYSQL = re.compile(r"Packet sequence number wrong.*$|Lost connection to MySQL server during query.*$")


def _plainly(reason: str) -> str:
    return _NOT_MYSQL.sub("what answered there did not answer as a MySQL server does", reason)


# Modes under which MySQL reads a query's text otherwise than the parser does. ANSI is the three together.
_READING_MODES = frozenset({"NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", "PIPES_AS_CONCAT", "ANSI"})


def failure(number: object, message: str) -> Failure:
    """Why MySQL or its driver refused, from the error number."""
    if number == _CANNOT_CONNECT:
        lowered = message.lower()
        return Failure.NAME_NOT_FOUND if any(w in lowered for w in _NAME_WORDS) else Failure.NO_ANSWER
    return _ERRORS.get(number, Failure.OTHER) if isinstance(number, int) else Failure.OTHER


# Rights that let an account change data or tables. CREATE TEMPORARY TABLES is
# left out: a temporary table is gone with the session and changes nothing that
# is stored. EXECUTE is left out because what a routine does cannot be read here.
_WRITES = frozenset(
    {
        "ALL",
        "ALL PRIVILEGES",
        "INSERT",
        "UPDATE",
        "DELETE",
        "CREATE",
        "DROP",
        "ALTER",
        "INDEX",
        "TRIGGER",
        "EVENT",
        "CREATE VIEW",
        "CREATE ROUTINE",
        "ALTER ROUTINE",
        "SUPER",
        "FILE",
    }
)
_NAME = r"`(?:[^`]|``)*`|\*"
_GRANT = re.compile(
    rf"^GRANT (?P<rights>.+?) ON (?:(?:TABLE|FUNCTION|PROCEDURE) )?(?P<db>{_NAME})\.(?P<object>{_NAME}) TO ",
    re.IGNORECASE,
)


def _covers(pattern: str, whole_database: bool, database: str) -> bool:
    """Whether a grant's database part applies to `database`.

    In a grant on a whole database, `%` and `_` in the name are wildcards
    unless a backslash precedes them. In a grant on one table, the name is the
    name.
    """
    if pattern == "*":
        return True
    name = pattern[1:-1].replace("``", "`")
    if not whole_database:
        return name == database
    # A pattern of literal characters, any one (_) and any run (%): matched without a regular expression,
    # which tried every way of placing a run of % and took longer by a power of how many there were.
    tokens: list[tuple[str, str]] = []
    i = 0
    while i < len(name):
        ch = name[i]
        if ch == "\\" and i + 1 < len(name):
            tokens.append(("char", name[i + 1]))
            i += 2
            continue
        tokens.append(("any",) * 2 if ch == "%" else ("one", "") if ch == "_" else ("char", ch))
        i += 1
    return _wildcard_match(tokens, database)


def _wildcard_match(tokens: list[tuple[str, str]], text: str) -> bool:
    """Whether `text` is matched by tokens: ("char", c), ("one", ""), ("any", "any"). In time proportional to
    the two lengths multiplied, with one step back to the last run at most."""
    t = s = 0
    star, mark = -1, 0
    while s < len(text):
        if t < len(tokens) and tokens[t][0] == "any":
            star, mark, t = t, s, t + 1
        elif t < len(tokens) and (tokens[t][0] == "one" or tokens[t][1] == text[s]):
            t, s = t + 1, s + 1
        elif star != -1:
            t, mark = star + 1, mark + 1
            s = mark
        else:
            return False
    while t < len(tokens) and tokens[t][0] == "any":
        t += 1
    return t == len(tokens)


def writes_granted(grants: list[str], database: str) -> WriteAccess:
    """What the lines of `SHOW GRANTS` say about changing `database`.

    Yes as soon as one line grants a right that changes data or tables there.
    No only when every line was understood and none does. A role granted to the
    account, or a line that could not be read, makes it "not known": a role's
    own rights are not in these lines.
    """
    unread, roles = 0, 0
    for line in grants:
        line = line.strip()
        if line.upper().startswith("GRANT PROXY "):
            continue
        found = _GRANT.match(line)
        if found is None:
            if " ON " in line.upper():
                unread += 1
            else:
                roles += 1
            continue
        if not _covers(found["db"], found["object"] == "*", database):
            continue
        # A right may name columns, as in UPDATE (`a`, `b`); the columns are dropped.
        rights = {r.strip().upper() for r in re.sub(r"\([^)]*\)", "", found["rights"]).split(",")}
        writing = sorted(rights & _WRITES)
        if writing:
            # An account with everything has a dozen; four say enough.
            named = ", ".join(writing[:4]) + (f" and {len(writing) - 4} more" if len(writing) > 4 else "")
            return WriteAccess(
                can_write=True, reason=f"The account is granted {named} on {found['db']}.{found['object']}"
            )
    if roles:
        return WriteAccess(can_write=None, reason="The account has roles, whose rights were not read")
    if unread:
        return WriteAccess(can_write=None, reason=f"{unread} of the account's grants could not be read")
    return WriteAccess(
        can_write=False,
        reason=f"None of the account's grants allows changing data or tables in database {database}. "
        "What a routine it may run does was not looked at",
    )


def _statement(sql: str) -> str:
    """One statement's text, without a closing semicolon."""
    return sql.strip().rstrip(";").strip()


def _quote(name: str) -> str:
    """A name as a MySQL identifier, for use inside `sqlalchemy.text`.

    A backtick inside it is doubled, so the name cannot end its own quoting. A
    colon is escaped, because `text` would otherwise read `:word` inside a name
    as a parameter to bind.
    """
    return "`" + name.replace("`", "``").replace(":", "\\:") + "`"


class MySQLConnector(Connector):
    def __init__(self, settings: ConnectionSettings) -> None:
        super().__init__(settings)
        if not settings.database:
            raise ConnectorError("A MySQL connection needs a database name")
        # URL.create keeps each field apart: a host or database name from a user
        # cannot add driver options or change another field.
        url = URL.create(
            "mysql+pymysql",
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
                # The driver's own limits, a little above MySQL's, so that MySQL's
                # clearer "execution time exceeded" error is the one normally seen.
                "read_timeout": settings.query_timeout_sec + 5,
                "write_timeout": settings.query_timeout_sec + 5,
                # Said both ways. Left unsaid, the driver tries an encrypted
                # connection and quietly settles for a plain one. A non-empty
                # `ssl` makes it required; the certificate is not checked.
                **({"ssl": {"verify_mode": "none"}} if settings.encrypted else {"ssl_disabled": True}),
            },
            # A schema read holds one connection for a moment. No pool to keep warm.
            pool_size=1,
            max_overflow=0,
            pool_pre_ping=True,
        )
        timeout_ms = settings.query_timeout_sec * 1000

        @event.listens_for(self._engine, "connect")
        def _guard(dbapi_connection, _record) -> None:  # noqa: ANN001
            # Runs for every new connection. An error here stops the connection
            # being used at all, which is the intent.
            with dbapi_connection.cursor() as cursor:
                cursor.execute("SET SESSION TRANSACTION READ ONLY")
                cursor.execute("SET SESSION MAX_EXECUTION_TIME = %s", (timeout_ms,))
                # Three modes change how MySQL reads the text of a query: whether a backslash escapes,
                # whether "..." is a text or a name, whether || joins texts. The parser reads SQL as MySQL
                # does without them; with one on, the server would run what the checks took for text.
                cursor.execute("SELECT @@SESSION.sql_mode")
                modes = [m for m in str(cursor.fetchone()[0] or "").split(",") if m and m not in _READING_MODES]
                cursor.execute("SET SESSION sql_mode = %s", (",".join(modes),))
                # An older driver carries on in the clear when the server has no
                # TLS, so what MySQL says about this session is what counts.
                cursor.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
                row = cursor.fetchone()
            if settings.encrypted and not (row and row[1]):
                raise ConnectorError(
                    "MySQL: an encrypted connection was asked for and the connection is not encrypted",
                    Failure.NOT_ENCRYPTED,
                )

        try:
            self._rows("SELECT 1")
        except ConnectorError:
            self.close()
            raise

    # -- helpers
    def _fail(self, e: Exception) -> ConnectorError:
        orig = getattr(e, "orig", None)
        number = orig.args[0] if orig is not None and orig.args else None
        if number in _ON_A_VALUE:
            # The message quotes the value it stopped on. Only the error's number is passed on.
            return ConnectorError(f"MySQL: {on_a_value(f'error {number}')}", Failure.OTHER)
        reason = _plainly(scrub(str(orig or e), self.settings))
        return ConnectorError(f"MySQL: {reason}", failure(number, reason))

    def _rows(self, sql: str, **params: object) -> list[tuple]:
        if self._engine is None:
            raise ConnectorError("The connection is closed")
        try:
            self.queries_sent += 1
            with self._engine.connect() as conn:
                return [tuple(r) for r in conn.execute(text(sql), params)]
        except SQLAlchemyError as e:
            raise self._fail(e) from e

    # -- interface
    def read_schema(self) -> SchemaInfo:
        db = self.settings.database
        # Aliases are needed: MySQL 8 returns these column names in upper case,
        # and an alias fixes the name whichever version answers.
        table_rows = self._rows(
            "SELECT table_name AS n, table_type AS t, table_rows AS r FROM information_schema.tables "
            "WHERE table_schema = :db ORDER BY table_name",
            db=db,
        )
        column_rows = self._rows(
            "SELECT table_name AS t, column_name AS c, data_type AS d, column_type AS ct, "
            "is_nullable AS n, ordinal_position AS p FROM information_schema.columns "
            "WHERE table_schema = :db ORDER BY table_name, ordinal_position",
            db=db,
        )
        key_rows = self._rows(
            "SELECT k.table_name AS t, k.constraint_name AS cn, c.constraint_type AS ct, k.column_name AS c, "
            "k.ordinal_position AS p, k.referenced_table_name AS rt, k.referenced_column_name AS rc, "
            "k.referenced_table_schema AS rs "
            "FROM information_schema.key_column_usage k "
            "JOIN information_schema.table_constraints c "
            "  ON c.constraint_schema = k.constraint_schema AND c.table_name = k.table_name "
            " AND c.constraint_name = k.constraint_name "
            "WHERE k.table_schema = :db AND c.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY') "
            "ORDER BY k.table_name, k.constraint_name, k.ordinal_position",
            db=db,
        )

        columns: dict[str, list[ColumnInfo]] = defaultdict(list)
        for table, name, native, column_type, nullable, position in column_rows:
            columns[table].append(
                ColumnInfo(
                    name=name,
                    data_type=data_type(native, column_type),
                    native_type=column_type,
                    nullable=nullable == "YES",
                    position=int(position),
                )
            )
        primary: dict[str, list[str]] = defaultdict(list)
        foreign: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
        for table, constraint, kind, column, _pos, ref_table, ref_column, ref_schema in key_rows:
            if kind == "PRIMARY KEY":
                primary[table].append(column)
            elif ref_table is not None and ref_schema == db:
                # A key to a table in another database is not a join within this one, even when a
                # table here has the same name: read as one, it would be a declared join, and trusted.
                foreign[(table, constraint)].append((column, ref_table, ref_column))

        tables = []
        for name, kind, rows in table_rows:
            is_view = kind == "VIEW"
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
                    # MySQL's figure is an estimate for InnoDB tables and absent
                    # for views. `count_rows` gives the exact number.
                    row_count=None if is_view or rows is None else int(rows),
                    row_count_exact=False,
                )
            )
        schema = SchemaInfo(database_type=DatabaseType.MYSQL, database=db, tables=tuple(tables))
        self._remember(schema)
        return schema

    # In everything below, table and column names are identifiers, which cannot
    # be bound parameters. Each is checked against the schema this connector
    # read (`_check`) and quoted as an identifier; values are always bound.

    def count_rows(self, table: str) -> int:
        self._check(table)
        return int(self._rows(f"SELECT COUNT(*) FROM {_quote(table)}")[0][0])  # noqa: S608

    @staticmethod
    def _source(table: str, columns: list[str], sample_rows: int | None) -> str:
        """What to read from: the table, or its first `sample_rows` rows."""
        if sample_rows is None:
            return _quote(table)
        cols = ", ".join(_quote(c) for c in columns)
        return f"(SELECT {cols} FROM {_quote(table)} LIMIT {int(sample_rows)}) AS s"  # noqa: S608

    def profile_table(self, table: str, columns: list[str], sample_rows: int | None = None) -> list[ColumnProfile]:
        self._check(table, columns)
        if not columns:
            return []
        parts = ["COUNT(*)"]
        for c in columns:
            q = _quote(c)
            parts += [
                f"COUNT({q})",
                f"COUNT(DISTINCT {q})",
                f"MAX(CHAR_LENGTH({q}))",
                f"AVG(CHAR_LENGTH({q}))",
            ]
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
        # Grouped on the bytes of the value, not on the column's collation: most
        # MySQL collations treat 'West' and 'WEST' as equal, and the graph keeps
        # each spelling as it is stored.
        rows = self._rows(
            f"SELECT ANY_VALUE(CAST({q} AS CHAR)) AS v, COUNT(*) AS n "  # noqa: S608
            f"FROM {self._source(table, [column], sample_rows)} WHERE {q} IS NOT NULL "
            f"GROUP BY CAST({q} AS BINARY) ORDER BY n DESC, v LIMIT :limit",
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
        ta, ca, tb, cb = _quote(table_a), _quote(column_a), _quote(table_b), _quote(column_b)

        def side(t1: str, c1: str, t2: str, c2: str) -> str:
            # Values are compared as text, so a number column and a text column
            # holding the same codes are seen to match. The other column's
            # distinct values are joined to, not looked up one by one: with no
            # index on either column, that is the difference between one pass
            # over the table and one pass per value.
            sample_of = f"SELECT DISTINCT CAST({c1} AS CHAR) AS v FROM {t1} WHERE {c1} IS NOT NULL LIMIT :n"  # noqa: S608
            other = f"SELECT DISTINCT CAST({c2} AS CHAR) AS v FROM {t2} WHERE {c2} IS NOT NULL"  # noqa: S608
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
            # A side that filled its sample may hold more values than were looked at.
            sampled=looked_a >= sample or looked_b >= sample,
        )

    def sample_values(self, table: str, column: str, limit: int) -> list[str]:
        self._check(table, [column])
        q = _quote(column)
        rows = self._rows(
            f"SELECT CAST({q} AS CHAR) FROM {_quote(table)} WHERE {q} IS NOT NULL LIMIT :limit",  # noqa: S608
            limit=limit,
        )
        return [str(r[0]) for r in rows]

    def checksum_table(self, table: str) -> str | None:
        """MySQL's own CHECKSUM TABLE, which reads every row. None for a view,
        for which MySQL gives no checksum."""
        self._check(table)
        rows = self._rows(f"CHECKSUM TABLE {_quote(table)}")
        value = rows[0][1] if rows else None
        return None if value is None else str(value)

    def explain(self, sql: str) -> None:
        if self._engine is None:
            raise ConnectorError("The connection is closed")
        try:
            self.queries_sent += 1
            with self._engine.connect() as conn:
                conn.exec_driver_sql("EXPLAIN " + _statement(sql).replace("%", "%%")).fetchall()
        except SQLAlchemyError as e:
            raise self._fail(e) from e

    def run(self, sql: str, max_rows: int) -> QueryResult:
        if self._engine is None:
            raise ConnectorError("The connection is closed")
        try:
            self.queries_sent += 1
            with self._engine.connect() as conn:
                # exec_driver_sql sends the text as it is: a colon or a percent
                # sign in a model's SQL is not read as a parameter.
                # Rows are read as they are asked for, not all received first: a query that returns
                # millions would otherwise fill this process's memory before the limit was applied.
                streamed = conn.execution_options(stream_results=True)
                result = streamed.exec_driver_sql(_statement(sql).replace("%", "%%"))
                columns = tuple(result.keys())
                rows = result.fetchmany(max_rows + 1)
                if len(rows) > max_rows:
                    # More is waiting. Closing the result would read it all; the connection is given up. The
                    # driver's cursor is told it has nothing left to read, or it tries to when it is cleaned up.
                    unread = getattr(getattr(result, "cursor", None), "_result", None)
                    if unread is not None:
                        unread.unbuffered_active = False
                    conn.invalidate()
                else:
                    result.close()
        except SQLAlchemyError as e:
            raise self._fail(e) from e
        return held_to_size(
            QueryResult(columns=columns, rows=tuple(tuple(r) for r in rows[:max_rows]), truncated=len(rows) > max_rows)
        )

    def write_access(self) -> WriteAccess:
        return writes_granted([str(r[0]) for r in self._rows("SHOW GRANTS")], self.settings.database)

    def is_encrypted(self) -> bool | None:
        rows = self._rows("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
        return bool(rows[0][1]) if rows else None

    def server_version(self) -> str:
        return str(self._rows("SELECT VERSION()")[0][0])

    def close(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
