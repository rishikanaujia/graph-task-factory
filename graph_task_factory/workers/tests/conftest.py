"""Fixtures for the workers' tests: the platform database, a pair of keys, and a connection to test."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import Connection, UsageLine, Workspace
from graph_task_factory.dal.testing import database, db, session_factory  # noqa: F401

# A small database with each kind of join evidence, for tests that need a real graph.
from graph_task_factory.engine.llm.base import Usage
from graph_task_factory.engine.tests.conftest import sales_paths, school_path, school_settings  # noqa: F401
from graph_task_factory.utils import sealing
from graph_task_factory.workers.settings import WorkerSettings

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PASSWORD = "hunter2-the-database-password"
KEYS = sealing.new_key_pair()


class Counted:
    """A scripted model that counts as the real clients do: each request, and a fixed number of tokens each way."""

    def __init__(
        self, inner: Any, model: str, provider: str = "scripted", sent: int = 1000, received: int = 100
    ) -> None:
        self.inner, self.provider, self.model, self.usage = inner, provider, model, Usage()
        self._sent, self._received = sent, received

    def generate(self, **asked: Any) -> Any:
        self.usage.requests += 1
        self.usage.prompt_tokens += self._sent
        self.usage.completion_tokens += self._received
        return self.inner.generate(**asked)


def usage_of(db: Session, kind: str, record_id: object) -> list[UsageLine]:  # noqa: F811
    """A record's usage lines, in the order they were written."""
    db.expire_all()
    found = db.query(UsageLine).filter(UsageLine.kind == kind, UsageLine.record_id == record_id)
    return sorted(found, key=lambda line: (line.at, line.model))


@pytest.fixture
def settings() -> WorkerSettings:
    return WorkerSettings(database_url="unused: the tests supply the sessions", secrets_private_key=KEYS[1])


@pytest.fixture
def make_connection(db: Session) -> Callable[..., Connection]:  # noqa: F811
    """Make a connection in a new workspace, its password sealed for it as the API would."""

    def make(**changes: object) -> Connection:
        workspace = Workspace(name="Analytics", created_at=NOW)
        db.add(workspace)
        db.flush()
        fields: dict[str, object] = {
            "workspace_id": workspace.id,
            "name": "Warehouse",
            "type": "postgresql",
            "host": "db.example.com",
            "port": 5432,
            "database": "shop",
            "schema_name": "sales",
            "account": "reader",
            "encrypted": True,
            "sealed_password": b"",
            "key_fingerprint": sealing.fingerprint(KEYS[0]),
            "created_at": NOW,
            "changed_at": NOW,
        }
        connection = Connection(**(fields | changes))
        db.add(connection)
        db.flush()
        if "sealed_password" not in changes:
            connection.sealed_password = sealing.seal(KEYS[0], str(connection.id), PASSWORD)
        db.commit()
        return connection

    return make
