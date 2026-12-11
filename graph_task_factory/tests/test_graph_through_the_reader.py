"""A graph read from the API through the real reader, from a store the engine built.

Everything else tests the two halves apart: the API with a stand-in reader,
the reader with its own client. Here the API's reader client calls the reader
itself, in this process, so that the address, the token and the shapes the two
exchange are tested as they run. Needs the platform test database; skipped
without.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from graph_task_factory.dal import builds
from graph_task_factory.dal.models import Connection
from graph_task_factory.dal.testing import database, db  # noqa: F401
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import build_graph
from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.engine.tests.conftest import school_path, school_settings  # noqa: F401
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import get_db
from graph_task_factory.server.graphs import HttpReader
from graph_task_factory.server.tests.conftest import ORIGIN, person, settings, team  # noqa: F401
from graph_task_factory.workers import stores
from graph_task_factory.workers.reader import ReaderSettings
from graph_task_factory.workers.reader import create_app as create_reader

TOKEN = "a-token-for-this-test"


@pytest.fixture
def reader_client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_reader(ReaderSettings(tmp_path / "data", TOKEN))
    with TestClient(app) as client:
        yield client
    app.state.stores.close()


def test_a_graph_built_by_the_engine_is_read_through_the_api(
    db: Session,  # noqa: F811
    settings,  # noqa: ANN001, F811
    team: dict,  # noqa: F811
    reader_client: TestClient,
    school_settings: ConnectionSettings,  # noqa: F811
    tmp_path: Path,
) -> None:
    """Tables, a table, a column's values, the joins and a search, each from the store through both services."""
    at = datetime.now(UTC)
    connection = Connection(
        workspace_id=team["workspace"].id,
        name="School",
        type="postgresql",
        host="db.example.com",
        port=5432,
        database="school",
        account="reader",
        sealed_password=b"sealed",
        key_fingerprint="0123456789abcdef",
        created_at=at,
        changed_at=at,
    )
    db.add(connection)
    db.flush()
    build = builds.claim(db, builds.start(db, connection.id, ["courses"], None, at, builds.BuildPatience()).id, at)
    with connect(school_settings) as connector:
        report = build_graph(
            connector, stores.store_path(tmp_path / "data", connection.id, build.id), str(connection.id)
        )
    builds.finish(db, build, at, "succeeded", snapshot=report.snapshot, report={})
    db.commit()

    app = create_app(settings, session_factory=lambda: db, reader=HttpReader(reader_client, TOKEN))  # type: ignore[arg-type]
    app.dependency_overrides[get_db] = lambda: db
    base = f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/graph"
    with TestClient(app, headers={"Origin": ORIGIN}) as client:
        client.post("/api/auth/sign-in", json={"email": "viewer@example.com", "password": "a long enough password"})

        tables = client.get(f"{base}/tables")
        assert tables.status_code == 200, tables.text
        assert tables.json()["build"]["id"] == str(build.id) and tables.json()["build"]["snapshot"] == report.snapshot
        assert "courses" in {t["name"] for t in tables.json()["tables"]}

        table = client.get(f"{base}/table", params={"name": "offerings"}).json()["table"]
        assert [c["name"] for c in table["columns"]] == ["offering_ref", "course_no", "offer_dept", "term"]
        assert any(j["to_table"] == "courses" and j["usable"] for j in table["joins"])

        page = client.get(f"{base}/values", params={"table": "offerings", "column": "offer_dept", "limit": 3}).json()[
            "page"
        ]
        assert (page["total"], len(page["values"])) == (8, 3)

        joins = client.get(f"{base}/joins", params={"table": "teams"}).json()["joins"]
        assert [(j["from_table"], j["evidence"]) for j in joins] == [("members", "key name")]

        found = client.get(f"{base}/search", params={"q": "MATH"}).json()["result"]
        assert {h["table"] for h in found["exact"]} == {"departments", "courses", "offerings"}

        # What the reader refuses comes through as the reader said it; a table that is not there is not found.
        missing = client.get(f"{base}/table", params={"name": "payroll"})
        assert (missing.status_code, missing.json()["error"]["code"]) == (404, "not_in_graph")

    # With the wrong token the API cannot read any graph, and says only that it cannot just now.
    locked = create_app(settings, session_factory=lambda: db, reader=HttpReader(reader_client, "wrong"))  # type: ignore[arg-type]
    locked.dependency_overrides[get_db] = lambda: db
    with TestClient(locked, headers={"Origin": ORIGIN}) as client:
        client.post("/api/auth/sign-in", json={"email": "viewer@example.com", "password": "a long enough password"})
        answer = client.get(f"{base}/tables")
        assert (answer.status_code, answer.json()["error"]["code"]) == (503, "graph_unavailable")
    assert uuid.UUID(str(build.id))
