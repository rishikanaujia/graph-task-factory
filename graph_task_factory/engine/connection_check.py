"""Checking a connection: can the database be reached, what can the account read, and could it write.

This is what the application's "Test" does and what `graph-task-factory test`
prints. It reads the catalogue and the account's rights and nothing else: no
value of any table is read, and nothing is written to find out whether a write
would be allowed.

A check never raises for a database that cannot be used; it returns why. An
account that can write is reported and is not a failure: the engine sends only
reads either way, and a read-only account is the stronger guarantee.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from graph_task_factory.engine.connectors import Connector, connect
from graph_task_factory.engine.errors import ConnectorError
from graph_task_factory.engine.models import ConnectionSettings, WriteAccess


class Outcome(StrEnum):
    """How a check ended. Every `errors.Failure` is one, by the same word."""

    OK = "ok"
    NAME_NOT_FOUND = "name_not_found"
    NO_ANSWER = "no_answer"
    NOT_ENCRYPTED = "not_encrypted"
    SIGN_IN_REFUSED = "sign_in_refused"
    NOT_FOUND = "not_found"
    TOO_LONG = "too_long"
    # Signed in, and the account can read no table or view.
    NOTHING_READABLE = "nothing_readable"
    OTHER = "other"


class Listed(BaseModel):
    """One table or view the account can read, as the check found it: a name and counts, never a value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    is_view: bool
    columns: int
    # The database's count of rows, or None when it gave none. `rows_exact` is False for an estimate.
    rows: int | None = None
    rows_exact: bool = False


class ConnectionCheck(BaseModel):
    """What a check found. A field is None when the check did not get far enough to learn it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: Outcome
    # One sentence for a person. Safe to show: it never holds the password.
    detail: str
    tables: int | None = None
    views: int | None = None
    # Every table and view that was read, for choosing a scope from. None when the check did not get that far.
    listed: tuple[Listed, ...] | None = None
    write_access: WriteAccess | None = None
    encrypted: bool | None = None
    server_version: str | None = None
    seconds: float = 0.0
    queries: int = 0

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.OK


def _count(n: int, word: str) -> str:
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def check_connection(
    settings: ConnectionSettings, open_connector: Callable[[ConnectionSettings], Connector] = connect
) -> ConnectionCheck:
    """Connect with `settings` and report what was found. `open_connector` is replaced in tests."""
    started = time.monotonic()
    connector: Connector | None = None
    found: dict[str, object] = {}
    try:
        connector = open_connector(settings)
        schema = connector.read_schema()
        tables = sum(1 for t in schema.tables if not t.is_view)
        views = len(schema.tables) - tables
        found = {
            "tables": tables,
            "views": views,
            "listed": tuple(
                Listed(
                    name=t.name,
                    is_view=t.is_view,
                    columns=len(t.columns),
                    rows=t.row_count,
                    rows_exact=t.row_count_exact,
                )
                for t in schema.tables
            ),
        }
        found["server_version"] = connector.server_version()
        found["encrypted"] = connector.is_encrypted()
        try:
            found["write_access"] = connector.write_access()
        except ConnectorError as e:
            # Not being allowed to read one's own rights says nothing about the
            # connection, so it is "not known" and not a failed check.
            found["write_access"] = WriteAccess(can_write=None, reason=f"The account's rights could not be read: {e}")
        if schema.tables:
            outcome, detail = (
                Outcome.OK,
                f"Connected. {_count(tables, 'table')} and {_count(views, 'view')} can be read.",
            )
        else:
            outcome = Outcome.NOTHING_READABLE
            detail = "Connected, but the account can read no table or view there."
    except ConnectorError as e:
        outcome, detail = Outcome(e.kind.value), str(e)
    finally:
        queries = connector.queries_sent if connector is not None else 0
        if connector is not None:
            connector.close()
    return ConnectionCheck(
        outcome=outcome, detail=detail, seconds=round(time.monotonic() - started, 2), queries=queries, **found
    )
