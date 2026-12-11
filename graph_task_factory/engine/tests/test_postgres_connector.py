"""The PostgreSQL connector.

The mapping and quoting tests need no database. The rest run only when
GTF_POSTGRES_TESTS=1 and read the connection from GTF_POSTGRES_HOST,
GTF_POSTGRES_PORT, GTF_POSTGRES_DATABASE, GTF_POSTGRES_USER and
GTF_POSTGRES_PASSWORD. They connect without encryption, which a development
container does not offer, unless GTF_POSTGRES_TLS=1. Each makes a schema of its own with the driver directly,
as an account that may create tables, fills it, and drops it afterwards; the
connector under test is only ever asked to read.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import SecretStr

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.connectors.postgres import PostgresConnector, _ident, _quote, data_type, failure
from graph_task_factory.engine.errors import ConnectorError, Failure
from graph_task_factory.engine.graph import GraphStore, build_graph
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, DataType

live = pytest.mark.skipif(os.environ.get("GTF_POSTGRES_TESTS") != "1", reason="set GTF_POSTGRES_TESTS=1 to run")

SETUP = """
CREATE TYPE {s}.mood AS ENUM ('calm', 'busy');
CREATE TABLE {s}.regions (region_code text PRIMARY KEY, region_name text NOT NULL);
CREATE TABLE {s}.shops (
    shop_id integer PRIMARY KEY, shop_name varchar(40) NOT NULL, region_code text REFERENCES {s}.regions,
    mood {s}.mood, is_open boolean, opened_on date, seen_at timestamptz, takings numeric(10, 2),
    extra jsonb, tag uuid, logo bytea, hours int4range);
CREATE TABLE {s}."Mixed Case" ("Odd:Name" text, n integer);
CREATE VIEW {s}.open_shops AS SELECT shop_id, shop_name FROM {s}.shops WHERE is_open;
CREATE MATERIALIZED VIEW {s}.shop_counts AS SELECT region_code, COUNT(*) AS n FROM {s}.shops GROUP BY region_code;
INSERT INTO {s}.regions VALUES ('N', 'North'), ('S', 'South'), ('E', 'East');
INSERT INTO {s}.shops
SELECT i, 'Shop ' || i, (ARRAY['N', 'S'])[i % 2 + 1], (ARRAY['calm', 'busy'])[i % 2 + 1]::{s}.mood, i % 5 <> 0,
       DATE '2024-01-01' + i, TIMESTAMPTZ '2024-01-01 00:00+00' + i * INTERVAL '1 hour', i * 1.5,
       jsonb_build_object('k', i % 3), NULL, NULL, NULL
FROM generate_series(1, 60) AS i;
INSERT INTO {s}."Mixed Case" VALUES ('West', 1), ('WEST', 2), ('West', 3), (NULL, 4);
"""


def _settings(**changes: object) -> ConnectionSettings:
    fields: dict[str, object] = {
        "type": DatabaseType.POSTGRESQL,
        "host": os.environ.get("GTF_POSTGRES_HOST", "127.0.0.1"),
        "port": int(os.environ.get("GTF_POSTGRES_PORT", "5432")),
        "database": os.environ.get("GTF_POSTGRES_DATABASE", ""),
        "user": os.environ.get("GTF_POSTGRES_USER", ""),
        "password": os.environ.get("GTF_POSTGRES_PASSWORD", ""),
        "encrypted": os.environ.get("GTF_POSTGRES_TLS") == "1",
    }
    return ConnectionSettings(**(fields | changes))


@pytest.fixture
def schema_settings() -> Iterator[ConnectionSettings]:
    """Settings for a schema made for this test and dropped after it."""
    import psycopg
    from psycopg import sql

    base = _settings()
    name = f"gtf_test_{os.getpid()}"
    ident = sql.Identifier(name)
    kwargs = {
        "host": base.host,
        "port": base.port,
        "dbname": base.database,
        "user": base.user,
        "password": base.password.get_secret_value(),
    }
    with psycopg.connect(**kwargs, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(ident))
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
        conn.execute(sql.SQL(SETUP).format(s=ident))
    try:
        yield _settings(schema_name=name)
    finally:
        with psycopg.connect(**kwargs, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(ident))


@pytest.mark.parametrize(
    ("type_name", "type_kind", "expected"),
    [
        ("varchar", "b", DataType.TEXT),
        ("bpchar", "b", DataType.TEXT),
        ("text", "b", DataType.TEXT),
        ("uuid", "b", DataType.TEXT),
        ("mood", "e", DataType.TEXT),
        ("int4", "b", DataType.INTEGER),
        ("int8", "b", DataType.INTEGER),
        ("numeric", "b", DataType.NUMBER),
        ("float8", "b", DataType.NUMBER),
        ("bool", "b", DataType.BOOLEAN),
        ("date", "b", DataType.DATE),
        ("timestamptz", "b", DataType.DATETIME),
        ("bytea", "b", DataType.BINARY),
        ("jsonb", "b", DataType.OTHER),
        ("int4range", "r", DataType.OTHER),
        ("_text", "b", DataType.OTHER),
    ],
)
def test_native_types_become_data_types(type_name: str, type_kind: str, expected: DataType) -> None:
    """Each PostgreSQL type maps to one DataType; an enum is text; json, ranges and arrays are OTHER."""
    assert data_type(type_name, type_kind) is expected


def test_identifiers_are_quoted() -> None:
    """A double quote inside a name is doubled; for bound-parameter text, a colon is escaped too."""
    assert _ident("orders") == '"orders"'
    assert _ident('od"d') == '"od""d"'
    assert _quote("a:b") == '"a\\:b"'


def test_a_database_name_is_required() -> None:
    """Without a database there is nothing to read; refused before connecting."""
    with pytest.raises(ConnectorError, match="needs a database name"):
        PostgresConnector(ConnectionSettings(type=DatabaseType.POSTGRESQL, database=""))


def test_an_unreachable_server_is_a_connector_error() -> None:
    """Nothing listens on the port: a ConnectorError, not a driver's exception, and no password in it."""
    settings = ConnectionSettings(
        type=DatabaseType.POSTGRESQL,
        host="127.0.0.1",
        port=1,
        database="shop",
        user="u",
        password="hunter2-secret",
        connect_timeout_sec=2,
    )
    with pytest.raises(ConnectorError) as raised:
        connect(settings)
    assert "hunter2-secret" not in str(raised.value)
    assert raised.value.kind is Failure.NO_ANSWER


@pytest.mark.parametrize(
    ("sqlstate", "message", "expected"),
    [
        ("28P01", 'password authentication failed for user "u"', Failure.SIGN_IN_REFUSED),
        ("28000", 'role "u" does not exist', Failure.SIGN_IN_REFUSED),
        ("3D000", 'database "nowhere" does not exist', Failure.NOT_FOUND),
        ("57014", "canceling statement due to statement timeout", Failure.TOO_LONG),
        (
            None,
            "connection failed: connection to server at 127.0.0.1, port 1 failed: Connection refused",
            Failure.NO_ANSWER,
        ),
        (None, "connection timeout expired", Failure.NO_ANSWER),
        (None, 'connection failed: FATAL: password authentication failed for user "u"', Failure.SIGN_IN_REFUSED),
        (None, 'connection failed: FATAL: role "u" does not exist', Failure.SIGN_IN_REFUSED),
        (None, 'connection failed: FATAL: database "nowhere" does not exist', Failure.NOT_FOUND),
        (None, "failed to resolve host 'db.invalid': [Errno 8] nodename nor servname provided", Failure.NAME_NOT_FOUND),
        (None, "could not translate host name to address: Name or service not known", Failure.NAME_NOT_FOUND),
        (None, "server does not support SSL, but SSL was required", Failure.NOT_ENCRYPTED),
        ("42P01", 'relation "x" does not exist', Failure.OTHER),
        (None, "something never seen before", Failure.OTHER),
    ],
)
def test_a_refusal_is_placed_by_its_code_or_its_words(sqlstate: str | None, message: str, expected: Failure) -> None:
    """Each SQLSTATE and each client sentence gives one reason; one that fits none is OTHER, not a guess."""
    assert failure(sqlstate, message) is expected


@live
def test_live_schema_is_read_from_the_one_schema(schema_settings: ConnectionSettings) -> None:
    """Tables, a view and a materialized view; types; a primary key and a foreign key with the column it points at."""
    with connect(schema_settings) as connector:
        schema = connector.read_schema()
    tables = {t.name: t for t in schema.tables}
    assert set(tables) == {"regions", "shops", "Mixed Case", "open_shops", "shop_counts"}
    assert tables["open_shops"].is_view and tables["shop_counts"].is_view and not tables["shops"].is_view
    assert tables["shop_counts"].columns and tables["open_shops"].row_count is None
    shops = tables["shops"]
    assert shops.primary_key == ("shop_id",)
    (key,) = shops.foreign_keys
    assert (key.columns, key.referenced_table, key.referenced_columns) == (
        ("region_code",),
        "regions",
        ("region_code",),
    )
    types = {c.name: c.data_type for c in shops.columns}
    assert types == {
        "shop_id": DataType.INTEGER,
        "shop_name": DataType.TEXT,
        "region_code": DataType.TEXT,
        "mood": DataType.TEXT,
        "is_open": DataType.BOOLEAN,
        "opened_on": DataType.DATE,
        "seen_at": DataType.DATETIME,
        "takings": DataType.NUMBER,
        "extra": DataType.OTHER,
        "tag": DataType.TEXT,
        "logo": DataType.BINARY,
        "hours": DataType.OTHER,
    }
    assert [c.position for c in shops.columns] == list(range(1, 13))
    assert next(c for c in shops.columns if c.name == "shop_name").native_type == "character varying(40)"
    assert not next(c for c in shops.columns if c.name == "shop_id").nullable


@live
def test_live_session_is_read_only_time_limited_and_on_one_schema(schema_settings: ConnectionSettings) -> None:
    """PostgreSQL reports the three settings, and they survive a failed statement and its rollback."""
    with PostgresConnector(schema_settings.model_copy(update={"query_timeout_sec": 7})) as connector:
        with pytest.raises(ConnectorError):
            connector.run("SELECT * FROM no_such_table", 1)
        ((read_only, limit, path),) = connector._rows(
            "SELECT current_setting('transaction_read_only'), current_setting('statement_timeout'), "
            "current_setting('search_path')"
        )
    assert (read_only, limit, path) == ("on", "7s", f'"{schema_settings.schema_name}"')


@live
def test_live_writes_are_refused_and_a_long_query_is_stopped(schema_settings: ConnectionSettings) -> None:
    """An insert, a table creation and a delete are refused by PostgreSQL; a five-second sleep is stopped at one."""
    with connect(schema_settings.model_copy(update={"query_timeout_sec": 1})) as connector:
        for statement in (
            "INSERT INTO regions VALUES ('X', 'x')",
            "CREATE TABLE zz (a integer)",
            "DELETE FROM shops",
        ):
            with pytest.raises(ConnectorError, match="read-only transaction"):
                connector.run(statement, 1)
        with pytest.raises(ConnectorError, match="statement timeout"):
            connector.run("SELECT pg_sleep(5)", 1)
        assert connector.count_rows("shops") == 60 and connector.count_rows("regions") == 3


@live
def test_live_a_query_reads_only_the_one_schema_and_keeps_its_text(schema_settings: ConnectionSettings) -> None:
    """Bare table names resolve in the schema; percent signs and colons in SQL are sent as they are; rows are capped."""
    with connect(schema_settings) as connector:
        result = connector.run("SELECT 'a%b' AS x, 5 % 3 AS m, 'c:d' AS y FROM regions WHERE region_name LIKE 'N%';", 5)
        assert (result.columns, result.rows) == (("x", "m", "y"), (("a%b", 2, "c:d"),))
        capped = connector.run("SELECT shop_id FROM shops ORDER BY shop_id", 10)
        assert len(capped.rows) == 10 and capped.truncated
        connector.explain("SELECT shop_name FROM shops WHERE shop_name LIKE 'Shop 1%'")
        with pytest.raises(ConnectorError, match="does not exist"):
            connector.explain("SELECT nothing FROM shops")


@live
def test_live_profiles_values_overlap_samples_and_checksum(schema_settings: ConnectionSettings) -> None:
    """Each connector method on known data, including a JSON column, an enum, and a quoted mixed-case name."""
    with connect(schema_settings) as connector:
        connector.read_schema()
        before = connector.queries_sent
        profiles = {p.column: p for p in connector.profile_table("shops", ["mood", "extra", "tag", "takings"])}
        assert connector.queries_sent - before == 1
        assert (profiles["mood"].non_null, profiles["mood"].distinct, profiles["mood"].max_length) == (60, 2, 4)
        assert profiles["extra"].distinct == 3 and profiles["tag"].non_null == 0 and profiles["takings"].distinct == 60
        sampled = connector.profile_table("shops", ["mood"], sample_rows=10)[0]
        assert sampled.rows == 10 and sampled.sampled

        moods = connector.distinct_values("shops", "mood", 10)
        assert [(v.value, v.rows) for v in moods.values] == [("busy", 30), ("calm", 30)] and not moods.truncated
        assert connector.distinct_values("shops", "shop_name", 5).truncated
        # Spellings that differ only in case stay apart, and a name needing quotes is read.
        odd = connector.distinct_values("Mixed Case", "Odd:Name", 10)
        assert [(v.value, v.rows) for v in odd.values] == [("West", 2), ("WEST", 1)]

        overlap = connector.overlap("shops", "region_code", "regions", "region_code", 100)
        assert (overlap.looked_a, overlap.found_a_in_b, overlap.looked_b, overlap.found_b_in_a) == (2, 2, 3, 2)
        assert len(connector.sample_values("shops", "shop_name", 7)) == 7

        first = connector.checksum_table("regions")
        assert first and first.startswith("3:") and first == connector.checksum_table("regions")
        assert first != connector.checksum_table("shops")
        assert connector.checksum_table("open_shops") is None
        with pytest.raises(ConnectorError, match="No table or view named"):
            connector.count_rows('shops"; DROP TABLE shops; --')


@live
def test_live_wrong_password_and_missing_schema_are_reported(schema_settings: ConnectionSettings) -> None:
    """A refused sign-in does not repeat the password tried; a schema that is not there is named."""
    with pytest.raises(ConnectorError) as raised:
        connect(_settings(password="definitely-not-the-password-41"))
    assert "definitely-not-the-password-41" not in str(raised.value)
    assert raised.value.kind is Failure.SIGN_IN_REFUSED
    with pytest.raises(ConnectorError, match="no schema named 'gtf_nowhere'") as raised:
        connect(_settings(schema_name="gtf_nowhere"))
    assert raised.value.kind is Failure.NOT_FOUND
    with pytest.raises(ConnectorError) as raised:
        connect(_settings(database="gtf_no_such_database"))
    assert raised.value.kind is Failure.NOT_FOUND


@live
def test_live_an_account_that_can_only_read_is_told_from_one_that_can_write(
    schema_settings: ConnectionSettings,
) -> None:
    """The schema's maker can write. A role granted only SELECT cannot, until it is granted UPDATE on one column."""
    import secrets

    import psycopg
    from psycopg import sql

    with connect(schema_settings) as connector:
        assert connector.write_access().can_write is True

    owner = {
        "host": schema_settings.host,
        "port": schema_settings.port,
        "dbname": schema_settings.database,
        "user": schema_settings.user,
        "password": schema_settings.password.get_secret_value(),
    }
    role, password = f"gtf_reader_{os.getpid()}", secrets.token_urlsafe(16)
    names = {"r": sql.Identifier(role), "s": sql.Identifier(schema_settings.schema_name)}
    with psycopg.connect(**owner, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP ROLE IF EXISTS {r}").format(**names))
        conn.execute(sql.SQL("CREATE ROLE {r} LOGIN PASSWORD {p}").format(p=sql.Literal(password), **names))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {s} TO {r}").format(**names))
        conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {s} TO {r}").format(**names))
    reader = schema_settings.model_copy(update={"user": role, "password": SecretStr(password)})
    try:
        with connect(reader) as connector:
            found = connector.write_access()
            assert found.can_write is False and "Other schemas were not looked at" in found.reason
            assert len(connector.read_schema().tables) == 5
        with psycopg.connect(**owner, autocommit=True) as conn:
            conn.execute(sql.SQL("GRANT UPDATE (region_name) ON {s}.regions TO {r}").format(**names))
        with connect(reader) as connector:
            found = connector.write_access()
            assert found.can_write is True and "1 of the" in found.reason
    finally:
        with psycopg.connect(**owner, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP OWNED BY {r}").format(**names))
            conn.execute(sql.SQL("DROP ROLE {r}").format(**names))


@live
def test_live_the_connection_is_encrypted_or_plain_as_asked(schema_settings: ConnectionSettings) -> None:
    """What PostgreSQL reports matches the setting; where the server has no TLS, asking for it is refused."""
    with connect(schema_settings) as connector:
        assert connector.is_encrypted() is schema_settings.encrypted
        assert connector.server_version()[0].isdigit()
        server_has_tls = connector.run("SHOW ssl", 1).rows[0][0] == "on"
    other = schema_settings.model_copy(update={"encrypted": not schema_settings.encrypted})
    if server_has_tls:
        with connect(other) as connector:
            assert connector.is_encrypted() is other.encrypted
    else:
        with pytest.raises(ConnectorError) as raised:
            connect(other)
        assert raised.value.kind is Failure.NOT_ENCRYPTED


@live
def test_live_a_graph_is_built_with_declared_joins(schema_settings: ConnectionSettings, tmp_path: Path) -> None:
    """The same build as for any database: roles, indexed values, the declared key as a join, and a snapshot."""
    with connect(schema_settings) as connector:
        report = build_graph(connector, tmp_path / "g", "pg-test")
    with GraphStore.open(report.path) as store:
        assert store.source()["database_type"] == "postgresql"
        assert [(h.table, h.column, h.rows) for h in store.find_value("BUSY")] == [("shops", "mood", 30)]
        declared = [j for j in store.joins("shops") if j["origin"] == "declared"]
        assert [(j["from_table"], j["from_column"], j["to_table"]) for j in declared] == [
            ("shops", "region_code", "regions")
        ]
        states = {t["name"]: t for t in store.snapshot_tables()}
        assert states["regions"]["checksum"].startswith("3:") and states["shops"]["rows"] == 60


def _failed_as(connector_class: type, orig: Exception) -> ConnectorError:
    """What a connector makes of a driver's error, without a database: only its settings are needed."""
    from sqlalchemy.exc import DBAPIError

    connector = object.__new__(connector_class)
    connector.settings = ConnectionSettings(type=DatabaseType.POSTGRESQL, database="shop", password="hunter2-secret")
    return connector._fail(DBAPIError("SELECT ...", {}, orig))


def test_a_query_that_fails_on_a_value_says_so_without_the_value() -> None:
    """PostgreSQL quotes the value it could not convert. A failed query's sentence is kept, shown and given
    back to a model, so only the kind of failure is passed on; a failure on a name still says the name."""

    class OnAValue(Exception):
        sqlstate = "22P02"

    class OnAName(Exception):
        sqlstate = "42703"

    failed = _failed_as(PostgresConnector, OnAValue('invalid input syntax for type integer: "alice@example.com"'))
    assert str(failed) == (
        "PostgreSQL: the query stopped on a value in the data that it could not convert or compute with "
        "(SQLSTATE 22P02)"
    )
    assert "alice" not in str(failed)
    named = _failed_as(PostgresConnector, OnAName('column "emial" does not exist'))
    assert str(named) == 'PostgreSQL: column "emial" does not exist'


@live
def test_live_a_cast_that_fails_on_a_stored_value_does_not_quote_it(schema_settings: ConnectionSettings) -> None:
    """Against a real server: a text column cast to a number fails, and what is said holds no stored value."""
    with connect(schema_settings) as connector:
        with pytest.raises(ConnectorError) as failed:
            connector.run("SELECT CAST(region_name AS integer) FROM regions", 5)
        with pytest.raises(ConnectorError) as dated:
            connector.run("SELECT CAST(shop_name AS date) FROM shops", 5)
    for said in (str(failed.value), str(dated.value)):
        assert said.startswith("PostgreSQL: the query stopped on a value in the data") and "SQLSTATE 22" in said
        assert '"' not in said


def test_a_failed_connection_does_not_say_what_address_was_reached_or_what_answered_there() -> None:
    """The client library names the address a host resolved to, and quotes the first byte of an answer that
    was not PostgreSQL. A person may name any host for a test; neither is passed on. Why it failed still is."""
    from graph_task_factory.engine.connectors.postgres import _plainly

    assert _plainly(
        'connection failed: connection to server at "192.168.65.254", port 3307 failed: '
        "expected authentication request from server, but received J"
    ) == (
        "connection failed: expected authentication request from server, what answered there is not a PostgreSQL server"
    )
    assert (
        _plainly(
            'connection to server at "db.example.com" (203.0.113.9), port 5432 failed: FATAL: password authentication '
            'failed for user "reader"'
        )
        == 'FATAL: password authentication failed for user "reader"'
    )
    assert _plainly("received invalid response to SSL negotiation: H") == (
        "what answered there is not a PostgreSQL server"
    )
    assert _plainly('column "emial" does not exist') == 'column "emial" does not exist'


@live
def test_live_a_query_of_millions_of_rows_gives_its_first_rows_without_receiving_the_rest(
    schema_settings: ConnectionSettings,
) -> None:
    """A hundred million rows asked for, five kept: the answer comes long before the time limit, and says there
    was more. Received whole before the limit was applied, they would fill the worker's memory until the time
    limit stopped it. (A set-returning function in FROM is made whole by PostgreSQL before its first row; two
    small ones joined are not, so it is their join that is streamed.)"""
    import time

    with connect(schema_settings) as connector:
        began = time.monotonic()
        result = connector.run(
            "SELECT a * 10000 + b FROM generate_series(0, 9999) AS a, generate_series(1, 10000) AS b", 5
        )
        took = time.monotonic() - began
        assert connector.run("SELECT COUNT(*) FROM regions", 5).rows[0][0] >= 1, "the connection is still good"
    assert len(result.rows) == 5 and result.truncated
    assert took < 10, f"took {took:.1f}s"
