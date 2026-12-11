"""The one interface every source database is reached through.

Nothing outside a connector contains SQL or behaviour specific to one database
type (CON-9). The rest of the engine holds a `Connector` and never asks which
database is behind it.

So far: reading the schema, counting rows, profiling a table's columns, reading
a column's distinct values, sampling a column, a table's checksum, the overlap
of two columns, planning and running a query, and three facts about the
connection itself: whether the account could write, whether the connection is
encrypted, and the server's version.

Table and column names passed to a connector must be ones its `read_schema`
returned. Anything else raises `ConnectorError` before a query is sent: a name
is the one thing that cannot be a bound parameter, so it is never taken on
trust.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from types import TracebackType
from typing import Self

from graph_task_factory.engine.errors import ConnectorError, Failure
from graph_task_factory.engine.models import (
    ColumnProfile,
    ConnectionSettings,
    DistinctValues,
    Overlap,
    QueryResult,
    SchemaInfo,
    WriteAccess,
)


class Connector(ABC):
    """A read-only connection to one source database.

    A connector sends only reads (CON-8), and every query it sends has a time
    limit (CON-7). It fails closed: when the database cannot be made read-only
    or cannot be given a time limit, opening the connector raises
    `ConnectorError` instead of carrying on without the guard.
    """

    def __init__(self, settings: ConnectionSettings) -> None:
        self.settings = settings
        # Statements sent to the source so far. A build has a cap on these
        # (GRF-10) and reads this to keep to it.
        self.queries_sent = 0
        # table -> its column names, filled by read_schema. What `_check` allows.
        self._columns: dict[str, frozenset[str]] | None = None

    def _remember(self, schema: SchemaInfo) -> None:
        self._columns = {t.name: frozenset(c.name for c in t.columns) for t in schema.tables}

    def _check(self, table: str, columns: tuple[str, ...] | list[str] = ()) -> None:
        """Refuse a table or column name the database did not give us."""
        if self._columns is None:
            self.read_schema()
        known = (self._columns or {}).get(table)
        if known is None:
            raise ConnectorError(f"No table or view named {table!r} in this database")
        for column in columns:
            if column not in known:
                raise ConnectorError(f"No column named {column!r} in {table!r}")

    @abstractmethod
    def read_schema(self) -> SchemaInfo:
        """Tables and views with their columns, declared keys and row counts.

        Row counts may be the database's estimates; each table says whether its
        count is exact.
        """

    @abstractmethod
    def count_rows(self, table: str) -> int:
        """The exact number of rows in a table or view. May scan the table.

        `table` must be a name `read_schema` returned; anything else raises
        `ConnectorError` before any query is sent.
        """

    @abstractmethod
    def profile_table(self, table: str, columns: list[str], sample_rows: int | None = None) -> list[ColumnProfile]:
        """A profile of each of `columns`, in one query.

        With `sample_rows`, only that many rows are read and every profile says
        it was sampled. Which rows is the database's choice; they are not
        random, which is why a sampled profile is labelled and not trusted for
        rare values.
        """

    @abstractmethod
    def distinct_values(self, table: str, column: str, limit: int, sample_rows: int | None = None) -> DistinctValues:
        """Up to `limit` distinct non-null values of a column, most frequent first,
        each with the rows that hold it. Values are returned as text."""

    @abstractmethod
    def overlap(self, table_a: str, column_a: str, table_b: str, column_b: str, sample: int) -> Overlap:
        """How many of each column's distinct values the other column also holds.

        Up to `sample` distinct values of each side are looked at, in one
        statement. The values are compared inside the database and only counts
        come back, so this is safe on a column marked as personal data.
        """

    @abstractmethod
    def sample_values(self, table: str, column: str, limit: int) -> list[str]:
        """Up to `limit` non-null values of a column as text, for testing what
        shape they have. Not distinct, not random, and not kept by callers."""

    @abstractmethod
    def checksum_table(self, table: str) -> str | None:
        """A value that changes when the table's contents change, or None when
        this database has no affordable way to compute one. Reads the table."""

    @abstractmethod
    def explain(self, sql: str) -> None:
        """Have the database plan `sql` without running it.

        Raises `ConnectorError` with the database's reason when it cannot: a
        table or column that does not exist, or a syntax error. Costs the
        database almost nothing.
        """

    @abstractmethod
    def run(self, sql: str, max_rows: int) -> QueryResult:
        """Run one statement and return up to `max_rows` rows.

        The connection is read-only and time-limited, so the database itself
        refuses a write and stops a query that runs too long. The caller is
        still expected to have checked that `sql` is a single SELECT: a
        read-only session does not see side effects inside functions.
        """

    @abstractmethod
    def write_access(self) -> WriteAccess:
        """Whether the account could change what this connector reads, from the
        database's record of its rights. Never attempts a write.

        "No" covers what was looked at, and the reason says what that was. It
        cannot see what a function the account may call does.
        """

    @abstractmethod
    def is_encrypted(self) -> bool | None:
        """Whether this connection to the server is encrypted, as the server reports it.
        None where the question does not apply or the server does not say."""

    @abstractmethod
    def server_version(self) -> str:
        """The database server's version, as it states it."""

    @abstractmethod
    def close(self) -> None:
        """Release the connection. Safe to call twice."""

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()


# What is said in place of a database's own words when a query stopped on a value in the data.
# A database quotes the value it could not convert or compare ('invalid input syntax for type
# integer: "..."'), and a failed query's sentence is kept, shown to members and given back to a
# model: the value would go where a row never may (SEC-5), whatever column it came from.
ON_A_VALUE = "the query stopped on a value in the data that it could not convert or compute with"


def on_a_value(code: str) -> str:
    """The sentence for a query that failed on a value, with the database's code for the kind of failure
    and nothing of what the database said."""
    return f"{ON_A_VALUE} ({code})"


# The most a query's result may hold, counted as the length of its values written out. A result is at most
# 500 rows, and a task's a few hundred characters; one long text in one cell made a package of any size,
# read whole by every page that showed it. A guess, far above any result a question has.
MAX_RESULT_CHARACTERS = 1_000_000


def held_to_size(result: QueryResult) -> QueryResult:
    """The result, or `ConnectorError` when its values hold more than `MAX_RESULT_CHARACTERS`."""
    total = 0
    for row in result.rows:
        for value in row:
            total += len(value) if isinstance(value, (str, bytes)) else 16
        if total > MAX_RESULT_CHARACTERS:
            raise ConnectorError(
                f"The result holds more than {MAX_RESULT_CHARACTERS:,} characters, which is more than a task's "
                "result may hold",
                Failure.TOO_LONG,
            )
    return result


def scrub(message: str, settings: ConnectionSettings) -> str:
    """`message` with the connection's password removed, and cut to one line.

    Database drivers sometimes repeat the sign-in details in an error. Every
    `ConnectorError` that quotes a driver goes through this, so a password can
    never reach a log, a report or a screen (SEC-4).
    """
    secret = settings.password.get_secret_value()
    if secret:
        message = message.replace(secret, "***")
    return re.sub(r"\s+", " ", message).strip()[:500]
