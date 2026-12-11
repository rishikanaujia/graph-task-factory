"""A connection test, and then a graph build, from the API to a worker and back, through a real queue.

Everything else tests the two halves apart: the API with the queue replaced by
a recorder, the job called directly. Here the API sends the job to Redis and a
Celery worker takes it from there, so that the job's name, the form of its
message and the worker's set-up are tested as they run.

Needs GTF_TEST_REDIS_URL as well as the platform test database; skipped
without. Only the last step is replaced: the engine's check and the engine's
build answer without connecting anywhere. The build is sent to the builder's
queue and the test to the other, as they are when the product runs.
"""

from __future__ import annotations

import os
import threading
import uuid
from datetime import UTC, datetime

import pytest
from celery.contrib.testing.worker import start_worker
from celery.signals import task_postrun
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import data_checks, scopes
from graph_task_factory.dal.models import ConnectionTest
from graph_task_factory.dal.testing import database, db, session_factory  # noqa: F401
from graph_task_factory.engine.connection_check import ConnectionCheck, Outcome
from graph_task_factory.engine.graph import BuildReport
from graph_task_factory.engine.graph.store import GraphCounts
from graph_task_factory.engine.models import ConnectionSettings, WriteAccess
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import get_db
from graph_task_factory.server.jobs import CeleryJobs
from graph_task_factory.server.tests.conftest import ORIGIN, SEALING_KEYS, person, settings, team  # noqa: F401
from graph_task_factory.utils.jobs import BUILD_GRAPH, CHECK_DATA, QUEUES, TEST_CONNECTION
from graph_task_factory.workers import stores
from graph_task_factory.workers.app import make_app
from graph_task_factory.workers.settings import WorkerSettings

REDIS_URL = os.environ.get("GTF_TEST_REDIS_URL", "")
DB_PASSWORD = "the-warehouse-password-91"
ORDERS = {"name": "orders", "is_view": False, "columns": 3, "rows": 10, "rows_exact": True}

pytestmark = pytest.mark.skipif(not REDIS_URL, reason="set GTF_TEST_REDIS_URL to run the test that needs a queue")


class _Source:
    """Stands in for a connection to the customer's database."""

    def __enter__(self) -> _Source:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def test_a_test_and_then_a_build_started_through_the_api_are_carried_out_by_workers(
    db: Session,  # noqa: F811
    session_factory: sessionmaker[Session],  # noqa: F811
    settings,  # noqa: ANN001, F811
    team: dict,  # noqa: F811
    tmp_path,  # noqa: ANN001
) -> None:
    """Add a connection through the API: a worker tests it. Choose a scope and build: a builder makes its graph."""
    seen: list[ConnectionSettings] = []

    def check(given: ConnectionSettings) -> ConnectionCheck:
        seen.append(given)
        return ConnectionCheck(
            outcome=Outcome.OK,
            detail="Connected. 2 tables and 0 views can be read.",
            tables=2,
            views=0,
            write_access=WriteAccess(can_write=False, reason="Read only"),
            encrypted=True,
            server_version="16.4",
        )

    def build(connector, path, source_id, options, progress):  # noqa: ANN001, ANN202
        built.append((source_id, options.scope))
        path.mkdir()
        (path / "graph.data").write_text("a store")
        return BuildReport(
            path=path,
            counts=GraphCounts(tables=1, columns=3, declared_joins=0),
            snapshot="s-7654321",
            read_seconds=0.1,
            write_seconds=0.1,
            disk_bytes=7,
            replaced=False,
        )

    built: list[tuple[str, tuple[str, ...]]] = []
    # Queues of this test's own, so that nothing else on the same Redis takes or leaves a message.
    # Two of them, named after the two the product has: a job sent to the wrong one is never taken.
    mark = uuid.uuid4().hex
    queues = {name: f"gtf-test-{mark}-{queue}" for name, queue in QUEUES.items()}
    workers = make_app(
        WorkerSettings(
            database_url="unused", secrets_private_key=SEALING_KEYS[1], queue_url=REDIS_URL, data_dir=tmp_path / "data"
        ),
        session_factory=session_factory,
        build_options={"build_fn": build, "open_connector": lambda _settings: _Source(), "beat_seconds": None},
        check=check,
    )
    workers.conf.task_routes = {name: {"queue": queue} for name, queue in queues.items()}
    done = {TEST_CONNECTION: threading.Event(), BUILD_GRAPH: threading.Event(), CHECK_DATA: threading.Event()}

    def finished(task=None, **_: object) -> None:  # noqa: ANN001
        if task is not None and task.name in done:
            done[task.name].set()

    task_postrun.connect(finished, weak=False)

    jobs = CeleryJobs(REDIS_URL, queues)
    assert jobs.answers() is True
    app = create_app(settings, session_factory=lambda: db, jobs=jobs)  # type: ignore[arg-type]
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app, headers={"Origin": ORIGIN}) as client:
            client.post("/api/auth/sign-in", json={"email": "editor@example.com", "password": "a long enough password"})
            added = client.post(
                f"/api/workspaces/{team['workspace'].id}/connections",
                json={
                    "name": "Warehouse",
                    "type": "postgresql",
                    "host": "93.184.216.34",
                    "port": 5432,
                    "database": "shop",
                    "account": "reader",
                    "password": DB_PASSWORD,
                },
            )
            assert added.status_code == 201, added.text
            assert added.json()["latest_test"]["status"] == "queued"
            assert client.get("/api/health").json()["queue_ready"] is True

            # The worker shares the test's database connection, so it is started only
            # now, and the test touches the database again only once the job is done.
            url = f"/api/workspaces/{team['workspace'].id}/connections/{added.json()['id']}"
            with start_worker(
                workers, pool="solo", perform_ping_check=False, queues=[queues[TEST_CONNECTION]], shutdown_timeout=30
            ):
                assert done[TEST_CONNECTION].wait(timeout=30), "no worker carried the test out"
            db.expire_all()
            shown = client.get(url).json()

            # The test passed, so there is something to choose from. Choose, and build.
            scopes.keep_catalogue(db, uuid.UUID(shown["id"]), shown["latest_test"]["finished_at"], [ORDERS])
            db.commit()
            assert client.put(f"{url}/scope", json={"tables": ["orders"]}).status_code == 200
            started = client.post(f"{url}/builds")
            assert started.status_code == 202, started.text
            with start_worker(
                workers, pool="solo", perform_ping_check=False, queues=[queues[BUILD_GRAPH]], shutdown_timeout=30
            ):
                assert done[BUILD_GRAPH].wait(timeout=30), "no builder carried the build out"
            db.expire_all()
            graph = client.get(url).json()["graph"]

            # A check of the connection's tasks, sent by name as the API will send it: the builder takes it
            # from its own queue. The connection has no task yet, so it has nothing to look at and says so.
            check = data_checks.start(db, uuid.UUID(shown["id"]), None, datetime.now(UTC), data_checks.CheckPatience())
            db.commit()
            jobs.send(CHECK_DATA, str(check.id))
            with start_worker(
                workers, pool="solo", perform_ping_check=False, queues=[queues[CHECK_DATA]], shutdown_timeout=30
            ):
                assert done[CHECK_DATA].wait(timeout=30), "no builder carried the check out"
            db.expire_all()
    finally:
        task_postrun.disconnect(finished)

    assert graph is not None and (graph["id"], graph["snapshot"]) == (started.json()["id"], "s-7654321")
    assert graph["report"]["tables"] == 1
    assert built == [(shown["id"], ("orders",))]
    store = stores.connection_dir(tmp_path / "data", uuid.UUID(shown["id"])) / graph["id"]
    assert (store / "graph.data").read_text() == "a store"

    test = shown["latest_test"]
    assert (test["status"], test["outcome"], test["tables"], test["can_write"]) == ("succeeded", "ok", 2, False)
    assert DB_PASSWORD not in str(shown)
    (given,) = seen
    assert given.password.get_secret_value() == DB_PASSWORD and given.host == "93.184.216.34"
    assert db.get(ConnectionTest, uuid.UUID(test["id"])).claimed_at is not None
    assert (check.status, check.tasks, check.stopped) == ("finished", 0, "")
    assert queues[CHECK_DATA] == queues[BUILD_GRAPH], "a check is the builder's"
