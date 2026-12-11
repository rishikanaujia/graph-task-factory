"""Checking a connection: what is found, and how each way of failing is reported."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from graph_task_factory.engine.connection_check import Outcome, check_connection
from graph_task_factory.engine.connectors import Connector, connect
from graph_task_factory.engine.errors import ConnectorError, Failure
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, WriteAccess


def test_a_database_that_opens_is_described(shop_settings: ConnectionSettings) -> None:
    """Tables and views are counted apart, with the version and whether the account could write."""
    found = check_connection(shop_settings)
    assert found.ok and found.outcome is Outcome.OK
    assert (found.tables, found.views) == (3, 1)
    assert found.detail == "Connected. 3 tables and 1 view can be read."
    assert found.server_version and found.server_version[0].isdigit()
    assert found.encrypted is None
    assert found.write_access is not None and found.write_access.can_write is True
    assert found.queries > 0
    # What a scope is chosen from: every table and view by name, with counts and no values.
    assert found.listed is not None
    assert [(t.name, t.is_view) for t in found.listed] == [
        ("active_customers", True),
        ("customers", False),
        ("orders", False),
        ("regions", False),
    ]
    assert sum(t.columns for t in found.listed) == 18 and found.listed[0].columns == 2


def test_a_file_that_cannot_be_written_is_reported_as_read_only(shop_path: Path) -> None:
    """The same database with its file made read-only: the check passes and says it cannot write."""
    shop_path.chmod(0o444)
    found = check_connection(ConnectionSettings(type=DatabaseType.SQLITE, database=str(shop_path)))
    assert found.ok and found.write_access is not None and found.write_access.can_write is False


def test_a_database_with_nothing_to_read_fails_the_check(tmp_path: Path) -> None:
    """It connected, but there is no table or view: not ok, and what was learned is still reported."""
    path = tmp_path / "empty.sqlite"
    sqlite3.connect(path).close()
    found = check_connection(ConnectionSettings(type=DatabaseType.SQLITE, database=str(path)))
    assert not found.ok and found.outcome is Outcome.NOTHING_READABLE
    assert (found.tables, found.views) == (0, 0) and found.server_version


def test_a_database_that_is_not_there_is_reported_not_raised(tmp_path: Path) -> None:
    """A failure to open is a result with its reason; nothing else is filled in with a guess."""
    found = check_connection(ConnectionSettings(type=DatabaseType.SQLITE, database=str(tmp_path / "missing.sqlite")))
    assert found.outcome is Outcome.NOT_FOUND and "No SQLite database file" in found.detail
    assert found.tables is None and found.write_access is None and found.server_version is None
    assert found.listed is None


@pytest.mark.parametrize("kind", list(Failure))
def test_every_reason_a_connector_gives_is_an_outcome(kind: Failure, shop_settings: ConnectionSettings) -> None:
    """Whatever reason a connector raises with, the check reports that reason and the connector's sentence."""

    def refuse(_settings: ConnectionSettings) -> Connector:
        raise ConnectorError("the database said no", kind)

    found = check_connection(shop_settings, refuse)
    assert not found.ok and found.outcome.value == kind.value and found.detail == "the database said no"


def test_rights_that_cannot_be_read_are_not_known_and_do_not_fail_the_check(
    shop_settings: ConnectionSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The account may not read its own rights: the connection is still good, and writing is 'not known'."""
    closed = []

    def open_it(settings: ConnectionSettings) -> Connector:
        connector = connect(settings)

        def no_rights() -> WriteAccess:
            raise ConnectorError("not allowed to see grants")

        monkeypatch.setattr(connector, "write_access", no_rights)
        real_close = connector.close
        monkeypatch.setattr(connector, "close", lambda: (closed.append(True), real_close())[1])
        return connector

    found = check_connection(shop_settings, open_it)
    assert found.ok
    assert found.write_access is not None and found.write_access.can_write is None
    assert "not allowed to see grants" in found.write_access.reason
    assert closed == [True]
