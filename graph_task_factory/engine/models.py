"""The data the engine passes between its parts.

Every model forbids unknown fields and is frozen: a value read from a database
or a model answer is either exactly this shape or refused, and nothing changes
it afterwards. Nothing here is specific to one database type; a connector turns
what its database says into these.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DatabaseType(StrEnum):
    MYSQL = "mysql"
    POSTGRESQL = "postgresql"
    # Used by the engine's own tests and fixtures, which need a database with
    # no server (docs/TDD.md, section 11). Also a real source for small files.
    SQLITE = "sqlite"


class DataType(StrEnum):
    """What kind of thing a column holds, the same across database types.

    Column roles (docs/DESIGN.md, section 3) are decided from this and from the
    column's profile, so a connector must map every native type to one of
    these. `OTHER` is for what fits none; it is never guessed into another.
    """

    TEXT = "text"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    BINARY = "binary"
    OTHER = "other"


class ConnectionSettings(_Model):
    """Where a source database is and how to sign in to it."""

    type: DatabaseType
    # For SQLite, the path of the file; host, port and user are unused.
    database: str
    host: str = ""
    port: int | None = None
    user: str = ""
    # For a database that has schemas inside it (PostgreSQL): the one to read. Empty means its default.
    schema_name: str = ""
    # SecretStr so that printing or logging the settings never shows it.
    password: SecretStr = SecretStr("")
    # Whether the connection to the server must be encrypted (TLS). When it must
    # and the server offers none, opening fails; it never carries on in the
    # clear. The server's certificate is not checked, so this stops someone
    # listening and does not prove which server answered. Unused by SQLite.
    encrypted: bool = True
    # Seconds to wait for the database to accept a connection.
    connect_timeout_sec: int = Field(default=10, ge=1)
    # Seconds one query may run. Every query the engine sends has a limit
    # (CON-7); 30 is a starting value, to be revisited when builds are measured.
    query_timeout_sec: int = Field(default=30, ge=1)


class WriteAccess(_Model):
    """Whether a database account could change the database, as the database states it.

    Read from the database's own record of the account's rights; nothing is
    written to find out. `None` means it could not be told, and `reason` says why.
    """

    can_write: bool | None
    reason: str


class ColumnInfo(_Model):
    name: str
    data_type: DataType
    # The type as the database states it, for people to read. Never parsed
    # outside the connector that produced it.
    native_type: str
    nullable: bool
    # 1-based position in the table, as the database orders its columns.
    position: int


class ForeignKey(_Model):
    """A foreign key the database declares. Inferred joins are not these."""

    columns: tuple[str, ...]
    referenced_table: str
    referenced_columns: tuple[str, ...]


class TableInfo(_Model):
    name: str
    is_view: bool
    columns: tuple[ColumnInfo, ...]
    primary_key: tuple[str, ...] = ()
    foreign_keys: tuple[ForeignKey, ...] = ()
    # None when the database gave no count. A view has none until it is counted.
    row_count: int | None = None
    # False when the count is the database's own estimate (MySQL keeps only an
    # estimate for InnoDB tables). An estimate of 0 does not mean empty.
    row_count_exact: bool = False


class ColumnProfile(_Model):
    """What a column holds, measured. Roles are decided from this."""

    column: str
    # Rows read to make this profile: the table's rows, or the sample's.
    rows: int
    non_null: int
    distinct: int
    # Lengths of the values as text; None for a column with no values or one
    # whose type has no meaningful length (numbers, dates, binary).
    max_length: int | None = None
    avg_length: float | None = None
    # True when the profile was made from part of the table (CON-6). Counts
    # are then of the sample, and a rare value may be missing.
    sampled: bool = False

    @property
    def unique(self) -> bool:
        """Every non-null value appears once. Of a sample, only a strong hint."""
        return self.non_null > 0 and self.distinct == self.non_null


class ValueCount(_Model):
    """One stored value of a column and how many rows hold it."""

    value: str
    rows: int


class DistinctValues(_Model):
    values: tuple[ValueCount, ...]
    # True when the column has more distinct values than were asked for.
    truncated: bool = False
    # True when read from part of the table; row counts are then of that part.
    sampled: bool = False


class Overlap(_Model):
    """How far two columns hold the same values, measured in the source.

    Up to a sample of each side's distinct values is looked at; `found` is how
    many of those the other column also holds.
    """

    looked_a: int
    found_a_in_b: int
    looked_b: int
    found_b_in_a: int
    # True when either side had more distinct values than were looked at.
    sampled: bool = False


class QueryResult(_Model):
    """What a query returned: column names and rows, as the database gave them."""

    columns: tuple[str, ...]
    rows: tuple[tuple[object, ...], ...]
    # True when the query had more rows than the limit; `rows` then holds the first of them.
    truncated: bool = False


class SchemaInfo(_Model):
    """Everything `Connector.read_schema` learned, in one value."""

    database_type: DatabaseType
    database: str
    tables: tuple[TableInfo, ...]

    @property
    def column_count(self) -> int:
        return sum(len(t.columns) for t in self.tables)

    @property
    def declared_foreign_key_count(self) -> int:
        return sum(len(t.foreign_keys) for t in self.tables)

    @property
    def tables_with_primary_key(self) -> int:
        return sum(1 for t in self.tables if t.primary_key)
