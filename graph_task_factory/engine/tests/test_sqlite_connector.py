"""The SQLite connector reads a schema faithfully and cannot write."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.connectors.sqlite import SQLiteConnector, _data_type
from graph_task_factory.engine.errors import ConnectorError
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, DataType


def test_tables_views_columns_and_counts_are_read(shop_settings: ConnectionSettings) -> None:
    """Three tables and a view come back with their columns in order and exact row counts."""
    with connect(shop_settings) as connector:
        schema = connector.read_schema()
    by_name = {t.name: t for t in schema.tables}
    assert sorted(by_name) == ["active_customers", "customers", "orders", "regions"]
    assert by_name["active_customers"].is_view and not by_name["customers"].is_view
    assert [c.name for c in by_name["regions"].columns] == ["region_cd", "region_name"]
    assert [c.position for c in by_name["regions"].columns] == [1, 2]
    assert {n: (t.row_count, t.row_count_exact) for n, t in by_name.items()} == {
        "active_customers": (2, True),
        "customers": (3, True),
        "orders": (3, True),
        "regions": (2, True),
    }
    assert schema.column_count == 2 + 7 + 7 + 2
    assert schema.database_type is DatabaseType.SQLITE


def test_declared_types_become_data_types(shop_settings: ConnectionSettings) -> None:
    """Each declared type maps to one DataType; a type that fits none is OTHER, not guessed."""
    with connect(shop_settings) as connector:
        schema = connector.read_schema()
    types = {c.name: c.data_type for t in schema.tables if t.name in ("customers", "orders") for c in t.columns}
    assert types["customer_name"] is DataType.TEXT
    assert types["segment"] is DataType.TEXT
    assert types["customer_id"] is DataType.INTEGER
    assert types["signup_date"] is DataType.DATE
    assert types["placed_at"] is DataType.DATETIME
    assert types["is_active"] is DataType.BOOLEAN
    assert types["lifetime_value"] is DataType.NUMBER
    assert types["amount"] is DataType.NUMBER
    assert types["receipt"] is DataType.BINARY
    assert types["payload"] is DataType.OTHER
    assert _data_type("") is DataType.OTHER


def test_nullability_is_read(shop_settings: ConnectionSettings) -> None:
    """NOT NULL columns are reported as not nullable."""
    with connect(shop_settings) as connector:
        customers = next(t for t in connector.read_schema().tables if t.name == "customers")
    nullable = {c.name: c.nullable for c in customers.columns}
    assert nullable["customer_name"] is False and nullable["segment"] is True


def test_primary_and_foreign_keys_are_read(shop_settings: ConnectionSettings) -> None:
    """A composite primary key keeps its order; foreign keys name their target."""
    with connect(shop_settings) as connector:
        schema = connector.read_schema()
    by_name = {t.name: t for t in schema.tables}
    assert by_name["orders"].primary_key == ("order_id", "line_no")
    assert by_name["regions"].primary_key == ("region_cd",)
    assert by_name["active_customers"].primary_key == ()
    (fk,) = by_name["orders"].foreign_keys
    assert (fk.columns, fk.referenced_table, fk.referenced_columns) == (
        ("customer_id",),
        "customers",
        ("customer_id",),
    )
    assert schema.declared_foreign_key_count == 2
    assert schema.tables_with_primary_key == 3


def test_count_rows_counts_a_table_and_a_view(shop_settings: ConnectionSettings) -> None:
    """An exact count, for a table and for a view."""
    with connect(shop_settings) as connector:
        assert connector.count_rows("orders") == 3
        assert connector.count_rows("active_customers") == 2


def test_count_rows_refuses_a_name_the_database_does_not_have(shop_settings: ConnectionSettings) -> None:
    """A name that is not a table is refused before any query: it cannot carry SQL."""
    with connect(shop_settings) as connector, pytest.raises(ConnectorError, match="No table or view"):
        connector.count_rows('orders"; DROP TABLE orders; --')


def test_a_table_name_with_a_quote_in_it_is_handled(tmp_path: Path) -> None:
    """An odd but real table name is quoted, not broken by."""
    path = tmp_path / "odd.sqlite"
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE "we""ird name" (x INTEGER)')
    conn.execute('INSERT INTO "we""ird name" VALUES (1), (2)')
    conn.commit()
    conn.close()
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(path))) as connector:
        (table,) = connector.read_schema().tables
        assert table.name == 'we"ird name' and table.row_count == 2
        assert connector.count_rows('we"ird name') == 2


def test_the_database_cannot_be_written_to(shop_settings: ConnectionSettings, shop_path: Path) -> None:
    """SQLite itself refuses a write on the connection; the file is unchanged."""
    before = shop_path.read_bytes()
    connector = SQLiteConnector(shop_settings)
    with pytest.raises(ConnectorError, match="readonly|read-only"):
        connector._query("INSERT INTO regions VALUES ('N', 'North')")
    with pytest.raises(ConnectorError):
        connector._query("CREATE TABLE made_by_test (x INTEGER)")
    connector.close()
    assert shop_path.read_bytes() == before


def test_a_missing_file_is_an_error_and_is_not_created(tmp_path: Path) -> None:
    """Opening a path with no database fails, and leaves no file behind."""
    path = tmp_path / "nothing.sqlite"
    with pytest.raises(ConnectorError, match="No SQLite database file"):
        connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(path)))
    assert not path.exists()


def test_a_query_that_runs_too_long_is_stopped(shop_path: Path) -> None:
    """A query past its time limit is interrupted and reported, not left running."""
    settings = ConnectionSettings(type=DatabaseType.SQLITE, database=str(shop_path), query_timeout_sec=1)
    connector = SQLiteConnector(settings)
    endless = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT COUNT(*) FROM n"
    with pytest.raises(ConnectorError, match="stopped after 1 s"):
        connector._query(endless)
    # The connection is still usable afterwards.
    assert connector.count_rows("regions") == 2
    connector.close()


def test_a_closed_connector_refuses_work_and_can_be_closed_twice(shop_settings: ConnectionSettings) -> None:
    """After close, a read is an error; closing again is harmless."""
    connector = connect(shop_settings)
    connector.close()
    connector.close()
    with pytest.raises(ConnectorError, match="closed"):
        connector.read_schema()
