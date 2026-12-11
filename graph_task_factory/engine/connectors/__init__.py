"""Connectors: one module per database type, behind `Connector`.

`connect` is the only place that knows which module serves which type.
"""

from __future__ import annotations

from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import UnsupportedDatabase
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType

__all__ = ["Connector", "connect"]


def connect(settings: ConnectionSettings) -> Connector:
    """A connector for `settings`. Raises `ConnectorError` if it cannot open."""
    # Imported here so that a database type's driver is loaded only when that
    # type is used.
    if settings.type is DatabaseType.MYSQL:
        from graph_task_factory.engine.connectors.mysql import MySQLConnector

        return MySQLConnector(settings)
    if settings.type is DatabaseType.POSTGRESQL:
        from graph_task_factory.engine.connectors.postgres import PostgresConnector

        return PostgresConnector(settings)
    if settings.type is DatabaseType.SQLITE:
        from graph_task_factory.engine.connectors.sqlite import SQLiteConnector

        return SQLiteConnector(settings)
    raise UnsupportedDatabase(f"No connector for database type {settings.type!r}")
