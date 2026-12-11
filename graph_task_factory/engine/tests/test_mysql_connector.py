"""The MySQL connector.

The mapping and quoting tests need no database. The rest run only when
GTF_MYSQL_TESTS=1 and read the connection from GTF_MYSQL_HOST, GTF_MYSQL_PORT,
GTF_MYSQL_DATABASE, GTF_MYSQL_USER and GTF_DB_PASSWORD, connecting without
encryption unless GTF_MYSQL_TLS=1. They only read: none
sends a statement that could change the database even if a guard were missing.
"""

from __future__ import annotations

import os

import pytest

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.connectors.base import scrub
from graph_task_factory.engine.connectors.mysql import MySQLConnector, _quote, data_type, failure, writes_granted
from graph_task_factory.engine.errors import ConnectorError, Failure
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, DataType

live = pytest.mark.skipif(os.environ.get("GTF_MYSQL_TESTS") != "1", reason="set GTF_MYSQL_TESTS=1 to run")


def _settings(**changes: object) -> ConnectionSettings:
    fields: dict[str, object] = {
        "type": DatabaseType.MYSQL,
        "host": os.environ.get("GTF_MYSQL_HOST", "127.0.0.1"),
        "port": int(os.environ.get("GTF_MYSQL_PORT", "3306")),
        "database": os.environ.get("GTF_MYSQL_DATABASE", ""),
        "user": os.environ.get("GTF_MYSQL_USER", ""),
        "password": os.environ.get("GTF_DB_PASSWORD", ""),
        "encrypted": os.environ.get("GTF_MYSQL_TLS") == "1",
    }
    return ConnectionSettings(**(fields | changes))


@pytest.mark.parametrize(
    ("native", "column_type", "expected"),
    [
        ("varchar", "varchar(40)", DataType.TEXT),
        ("enum", "enum('a','b')", DataType.TEXT),
        ("int", "int", DataType.INTEGER),
        ("bigint", "bigint unsigned", DataType.INTEGER),
        ("tinyint", "tinyint(1)", DataType.BOOLEAN),
        ("tinyint", "tinyint(4)", DataType.INTEGER),
        ("decimal", "decimal(12,2)", DataType.NUMBER),
        ("float", "float", DataType.NUMBER),
        ("date", "date", DataType.DATE),
        ("timestamp", "timestamp", DataType.DATETIME),
        ("blob", "blob", DataType.BINARY),
        ("json", "json", DataType.OTHER),
        ("geometry", "geometry", DataType.OTHER),
        ("VARCHAR", "VARCHAR(10)", DataType.TEXT),
    ],
)
def test_native_types_become_data_types(native: str, column_type: str, expected: DataType) -> None:
    """Each MySQL type maps to one DataType; tinyint(1) is a boolean; an unlisted type is OTHER."""
    assert data_type(native, column_type) is expected


def test_identifiers_are_quoted() -> None:
    """A backtick inside a name is doubled, so a name cannot end its own quoting."""
    assert _quote("orders") == "`orders`"
    assert _quote("od`d") == "`od``d`"


def test_a_database_name_is_required() -> None:
    """Without a database there is nothing to read; refused before connecting."""
    with pytest.raises(ConnectorError, match="needs a database name"):
        MySQLConnector(ConnectionSettings(type=DatabaseType.MYSQL, database=""))


def test_an_error_message_never_holds_the_password() -> None:
    """Text quoted from a driver has the password removed and is cut to one line."""
    settings = ConnectionSettings(type=DatabaseType.MYSQL, database="dw", password="hunter2-secret")
    message = scrub("Access denied\n for user x using 'hunter2-secret'", settings)
    assert "hunter2-secret" not in message and "\n" not in message
    assert message == "Access denied for user x using '***'"


def test_an_unreachable_server_is_a_connector_error() -> None:
    """Nothing listens on the port: a ConnectorError, not a driver's exception, and no password in it."""
    settings = ConnectionSettings(
        type=DatabaseType.MYSQL,
        host="127.0.0.1",
        port=1,
        database="dw",
        user="u",
        password="hunter2-secret",
        connect_timeout_sec=2,
    )
    with pytest.raises(ConnectorError) as raised:
        connect(settings)
    assert "hunter2-secret" not in str(raised.value)
    assert raised.value.kind is Failure.NO_ANSWER


@pytest.mark.parametrize(
    ("number", "message", "expected"),
    [
        (1045, "Access denied for user 'u'@'h' (using password: YES)", Failure.SIGN_IN_REFUSED),
        (1049, "Unknown database 'nowhere'", Failure.NOT_FOUND),
        (1044, "Access denied for user 'u'@'h' to database 'dw'", Failure.NOT_FOUND),
        (3024, "Query execution was interrupted, maximum statement execution time exceeded", Failure.TOO_LONG),
        (2003, "Can't connect to MySQL server on '127.0.0.1' ([Errno 61] Connection refused)", Failure.NO_ANSWER),
        (
            2003,
            "Can't connect to MySQL server on 'db.invalid' ([Errno 8] nodename nor servname provided)",
            Failure.NAME_NOT_FOUND,
        ),
        (
            2003,
            "Can't connect to MySQL server on 'db.invalid' ([Errno -2] Name or service not known)",
            Failure.NAME_NOT_FOUND,
        ),
        (2026, "SSL is required but the server doesn't support it", Failure.NOT_ENCRYPTED),
        (1146, "Table 'dw.x' doesn't exist", Failure.OTHER),
        (None, "something never seen before", Failure.OTHER),
    ],
)
def test_a_refusal_is_placed_by_its_number(number: int | None, message: str, expected: Failure) -> None:
    """Each error number gives one reason; 2003 is split by the system's sentence; an unlisted one is OTHER."""
    assert failure(number, message) is expected


TO = "TO `u`@`%`"


@pytest.mark.parametrize(
    ("grants", "expected", "said"),
    [
        # The usual read-only account.
        (
            [f"GRANT USAGE ON *.* {TO}", f"GRANT SELECT, SHOW VIEW ON `dw`.* {TO}"],
            False,
            "None of the account's grants",
        ),
        # Everything, everywhere: root.
        ([f"GRANT ALL PRIVILEGES ON *.* {TO} WITH GRANT OPTION"], True, "ALL PRIVILEGES on *.*"),
        ([f"GRANT SELECT, INSERT, UPDATE ON `dw`.* {TO}"], True, "INSERT, UPDATE on `dw`.*"),
        # One table, and one column of a table.
        ([f"GRANT SELECT ON `dw`.* {TO}", f"GRANT DELETE ON `dw`.`orders` {TO}"], True, "DELETE on `dw`.`orders`"),
        ([f"GRANT SELECT, UPDATE (`name`, `city`) ON `dw`.`people` {TO}"], True, "UPDATE on `dw`.`people`"),
        # Rights on another database say nothing about this one.
        ([f"GRANT ALL PRIVILEGES ON `other`.* {TO}", f"GRANT SELECT ON `dw`.* {TO}"], False, "None"),
        # In a grant on a whole database, % and _ are wildcards; escaped, they are themselves.
        ([f"GRANT INSERT ON `d%`.* {TO}"], True, "INSERT"),
        ([f"GRANT INSERT ON `d_`.* {TO}"], True, "INSERT"),
        ([f"GRANT INSERT ON `d\\_`.* {TO}"], False, "None"),
        # In a grant on one table, the database's name is only its name.
        ([f"GRANT INSERT ON `d_`.`t` {TO}"], False, "None"),
        # Temporary tables and routines are not counted as writing.
        ([f"GRANT SELECT, CREATE TEMPORARY TABLES, EXECUTE ON `dw`.* {TO}"], False, "None"),
        # Server-wide rights that are not about data.
        ([f"GRANT BACKUP_ADMIN,SYSTEM_VARIABLES_ADMIN ON *.* {TO}", f"GRANT PROXY ON ``@`` {TO}"], False, "None"),
        # A role's rights are not in these lines, so the answer is not known...
        ([f"GRANT SELECT ON `dw`.* {TO}", f"GRANT `writer`@`%` {TO}"], None, "roles"),
        # ...unless a line already says yes.
        ([f"GRANT `writer`@`%` {TO}", f"GRANT DROP ON `dw`.* {TO}"], True, "DROP"),
        # A line that cannot be read is never read as "no".
        ([f"GRANT SELECT ON dw.* {TO}"], None, "could not be read"),
    ],
)
def test_grants_say_whether_the_account_can_write(grants: list[str], expected: bool | None, said: str) -> None:
    """`SHOW GRANTS` read for one database: yes, no, or not known with the reason."""
    found = writes_granted(grants, "dw")
    assert found.can_write is expected
    assert said in found.reason


@live
def test_live_schema_is_read() -> None:
    """The development database: tables with columns, and counts marked as estimates."""
    with connect(_settings()) as connector:
        schema = connector.read_schema()
        assert schema.tables, "the database has no tables"
        assert all(t.columns for t in schema.tables)
        assert all(not t.row_count_exact for t in schema.tables)
        assert {c.data_type for t in schema.tables for c in t.columns} <= set(DataType)
        first = schema.tables[0].name
        assert connector.count_rows(first) >= 0


@live
def test_live_session_is_read_only_and_time_limited() -> None:
    """MySQL reports the session as read-only with the time limit that was asked for."""
    connector = MySQLConnector(_settings(query_timeout_sec=7))
    try:
        ((read_only, limit_ms),) = connector._rows(
            "SELECT @@session.transaction_read_only, @@session.max_execution_time"
        )
    finally:
        connector.close()
    assert int(read_only) == 1
    assert int(limit_ms) == 7000


@live
def test_live_wrong_password_is_reported_without_the_password() -> None:
    """A refused sign-in is a ConnectorError that does not repeat the password tried."""
    with pytest.raises(ConnectorError) as raised:
        connect(_settings(password="definitely-not-the-password-41"))
    assert "definitely-not-the-password-41" not in str(raised.value)


@live
def test_live_profiles_values_samples_and_checksum() -> None:
    """On the development database: a profile in one query, distinct values, a sample and a checksum."""
    with connect(_settings()) as connector:
        schema = connector.read_schema()
        table = max((t for t in schema.tables if t.row_count), key=lambda t: len(t.columns))
        columns = [c.name for c in table.columns if c.data_type is DataType.TEXT][:5]
        before = connector.queries_sent
        profiles = connector.profile_table(table.name, columns)
        assert connector.queries_sent - before == 1
        assert [p.column for p in profiles] == columns and all(p.rows > 0 for p in profiles)
        sampled = connector.profile_table(table.name, columns[:1], sample_rows=10)[0]
        assert sampled.rows == 10 and sampled.sampled
        found = connector.distinct_values(table.name, columns[0], limit=3)
        assert len(found.values) <= 3 and all(v.rows > 0 for v in found.values)
        assert len(connector.sample_values(table.name, columns[0], 5)) <= 5
        first, again = connector.checksum_table(table.name), connector.checksum_table(table.name)
        assert first is not None and first == again
        with pytest.raises(ConnectorError, match="No column named"):
            connector.profile_table(table.name, ["no such column"])


@live
def test_live_overlap_of_a_column_with_itself_is_complete() -> None:
    """On the development database: every value of a column is found in the same column, in one statement."""
    with connect(_settings()) as connector:
        schema = connector.read_schema()
        table = next(t for t in schema.tables if t.row_count)
        column = table.columns[0].name
        before = connector.queries_sent
        found = connector.overlap(table.name, column, table.name, column, sample=50)
        assert connector.queries_sent - before == 1
        assert found.looked_a == found.found_a_in_b == found.looked_b == found.found_b_in_a > 0


@live
def test_live_a_query_is_planned_and_run_and_a_write_is_refused_by_mysql() -> None:
    """On the development database: explain, run with a row limit, a percent sign in the SQL, and a refused write."""
    with connect(_settings()) as connector:
        table = next(t for t in connector.read_schema().tables if (t.row_count or 0) > 20)
        column = table.columns[0].name
        query = f"SELECT `{column}` FROM `{table.name}`"
        connector.explain(query)
        result = connector.run(query, 5)
        assert len(result.rows) == 5 and result.truncated and result.columns == (column,)
        counted = connector.run(f"SELECT COUNT(*) AS n FROM `{table.name}` WHERE `{column}` LIKE '%'", 5)
        assert counted.columns == ("n",) and not counted.truncated and int(counted.rows[0][0]) > 0
        with pytest.raises(ConnectorError):
            connector.explain("SELECT no_such_column FROM no_such_table")
        # The session is read-only: MySQL itself refuses a statement that would create something.
        with pytest.raises(ConnectorError, match="(?i)read.only"):
            connector.run("CREATE TEMPORARY TABLE gtf_never_made SELECT 1 AS one", 5)


@live
def test_live_the_account_and_the_connection_are_described() -> None:
    """On the development database: its grants are read, and MySQL reports the connection as it was asked for."""
    settings = _settings()
    with connect(settings) as connector:
        found = connector.write_access()
        assert found.reason
        if settings.user == "root":
            assert found.can_write is True
        assert connector.is_encrypted() is settings.encrypted
        assert connector.server_version()[0].isdigit()


@live
def test_live_an_unknown_database_and_a_refused_sign_in_are_told_apart() -> None:
    """Each failure carries its reason, so a caller can say which it was without reading the driver's words."""
    with pytest.raises(ConnectorError) as raised:
        connect(_settings(password="definitely-not-the-password-41"))
    assert raised.value.kind is Failure.SIGN_IN_REFUSED
    with pytest.raises(ConnectorError) as raised:
        connect(_settings(database="gtf_no_such_database"))
    assert raised.value.kind is Failure.NOT_FOUND


def test_a_query_that_fails_on_a_value_says_so_without_the_value() -> None:
    """MySQL quotes the value it stopped on ("Truncated incorrect DOUBLE value: '...'"). Only the error's
    number is passed on; a failure on a name still says the name."""
    from sqlalchemy.exc import DBAPIError

    from graph_task_factory.engine.connectors.mysql import MySQLConnector

    connector = object.__new__(MySQLConnector)
    connector.settings = ConnectionSettings(type=DatabaseType.MYSQL, database="dw", password="hunter2-secret")

    def failed(number: int, said: str) -> str:
        return str(connector._fail(DBAPIError("SELECT ...", {}, Exception(number, said))))

    for number, said in (
        (1292, "Truncated incorrect DOUBLE value: 'alice@example.com'"),
        (1366, "Incorrect integer value: 'alice@example.com' for column 'n' at row 1"),
        (1690, "BIGINT value is out of range in '(`dw`.`t`.`salary` * 99999999999)'"),
    ):
        text = failed(number, said)
        assert text == (
            "MySQL: the query stopped on a value in the data that it could not convert or compute with "
            f"(error {number})"
        )
        assert "alice" not in text and "salary" not in text
    assert "Unknown column 'emial' in 'field list'" in failed(1054, "Unknown column 'emial' in 'field list'")


def test_a_failed_connection_does_not_quote_what_answered_that_was_not_mysql() -> None:
    """The driver quotes a byte of an answer that was not MySQL's. It is not passed on."""
    from graph_task_factory.engine.connectors.mysql import _plainly

    assert _plainly("(2013, 'Packet sequence number wrong - got 45 expected 0')").startswith("(2013, 'what answered")
    assert "45" not in _plainly("Packet sequence number wrong - got 45 expected 0")
    assert _plainly("(1045, \"Access denied for user 'x'\")") == "(1045, \"Access denied for user 'x'\")"


@live
def test_live_a_query_of_millions_of_rows_gives_its_first_rows_without_receiving_the_rest() -> None:
    """The largest table joined with itself three times over, five rows kept: the answer comes at once and says
    there was more, and the next query runs on a connection that still has its guards."""
    import time

    with connect(_settings()) as connector:
        ((largest,),) = connector._rows(
            "SELECT table_name AS n FROM information_schema.tables "
            "WHERE table_schema = :db AND table_type = 'BASE TABLE' ORDER BY table_rows DESC LIMIT 1",
            db=connector.settings.database,
        )
        began = time.monotonic()
        result = connector.run(f"SELECT 1 FROM {_quote(largest)} a, {_quote(largest)} b, {_quote(largest)} c", 5)  # noqa: S608
        took = time.monotonic() - began
        assert len(result.rows) == 5 and result.truncated
        assert connector.run("SELECT 1", 5).rows == ((1,),)
        with pytest.raises(ConnectorError):
            connector.run("CREATE TABLE gtf_should_not_exist (n int)", 5)
    # Well inside the time limit of 30 s: received whole, it would run into it.
    assert took < 20, f"took {took:.1f}s"
