"""A task read through the API from a package the runner wrote, by way of the real reader.

Everything else tests the halves apart: the runner writes a package, the reader
reads one made by hand, the API is given a stand-in reader. Here a run is
carried out by the run job with scripted models on a real graph, and the task
it accepts is then read through the API, whose reader client calls the reader
itself. So the package's place, the token and the shapes the services exchange
are tested as they run. Needs the platform test database; skipped without.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds, runs
from graph_task_factory.dal.models import Connection
from graph_task_factory.dal.testing import database, db, session_factory  # noqa: F401
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import GraphStore, build_graph
from graph_task_factory.engine.llm import ScriptedLLM
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.stages.outline import OutlineOptions, draw_outlines
from graph_task_factory.engine.tests.conftest import sales_paths  # noqa: F401
from graph_task_factory.engine.tests.test_pipeline import intent, question_for, solver_for, sql_for, written
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import DOWNLOAD_HEADER, get_db
from graph_task_factory.server.graphs import HttpReader
from graph_task_factory.server.tests.conftest import ORIGIN, SEALING_KEYS, person, settings, team  # noqa: F401
from graph_task_factory.utils import sealing
from graph_task_factory.workers import stores
from graph_task_factory.workers.reader import ReaderSettings
from graph_task_factory.workers.reader import create_app as create_reader
from graph_task_factory.workers.runs import RunClients, run_run
from graph_task_factory.workers.settings import WorkerSettings

TOKEN = "a-token-for-this-test"


@pytest.fixture
def reader_client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_reader(ReaderSettings(tmp_path / "data", TOKEN))
    with TestClient(app) as client:
        yield client
    app.state.stores.close()


def test_a_task_the_runner_accepted_is_read_through_the_api_with_its_result_and_its_graph(
    db: Session,  # noqa: F811
    session_factory: sessionmaker[Session],  # noqa: F811
    settings,  # noqa: ANN001, F811
    team: dict,  # noqa: F811
    reader_client: TestClient,
    sales_paths: tuple[Path, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    """The run job accepts a task and writes its package; the API lists it as waiting and returns its question,
    SQL and result as the package has them, with its tables unchanged in the graph it was made from."""
    data, at = tmp_path / "data", datetime.now(UTC)
    source = ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))
    connection = Connection(
        workspace_id=team["workspace"].id,
        name="Sales",
        type="postgresql",
        host="93.184.216.34",
        port=5432,
        database="sales",
        account="reader",
        sealed_password=b"",
        key_fingerprint=sealing.fingerprint(SEALING_KEYS[0]),
        created_at=at,
        changed_at=at,
    )
    db.add(connection)
    db.flush()
    connection.sealed_password = sealing.seal(SEALING_KEYS[0], str(connection.id), "the-sales-password-17")
    build = builds.claim(db, builds.start(db, connection.id, ["orders"], None, at, builds.BuildPatience()).id, at)
    with connect(source) as connector:
        report = build_graph(connector, stores.store_path(data, connection.id, build.id), str(connection.id))
    builds.finish(db, build, at, "succeeded", snapshot=report.snapshot, report={}, decisions={})
    with GraphStore.open(stores.existing_store(data, connection.id, build.id)) as store:
        outline = draw_outlines(store, OutlineOptions(count=8)).outlines[0]
        solver = solver_for(draw_outlines(store, OutlineOptions(count=16)).outlines)
    asked = {"count": 1, "shapes": ["filter", "join", "aggregate", "ranking"], "max_joins": 3, "repairs": 2}
    run = runs.start(db, connection.id, build.id, asked, 7, None, at)
    db.commit()

    clients = RunClients(designer=ScriptedLLM([intent("Kept")]), author=ScriptedLLM([written(outline)]), solver=solver)
    worker = WorkerSettings(database_url="unused", secrets_private_key=SEALING_KEYS[1], data_dir=data)
    assert run_run(
        session_factory,
        run.id,
        worker,
        clients,
        open_connector=lambda _settings: connect(source),
        resolve=lambda _host, _port: ["93.184.216.34"],
        beat_seconds=None,
    )
    db.expire_all()

    app = create_app(settings, session_factory=lambda: db, reader=HttpReader(reader_client, TOKEN))  # type: ignore[arg-type]
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app, headers={"Origin": ORIGIN, DOWNLOAD_HEADER: "1"}) as client:
        client.post("/api/auth/sign-in", json={"email": "editor@example.com", "password": "a long enough password"})
        url = f"/api/workspaces/{team['workspace'].id}/tasks"
        listed = client.get(url).json()
        assert listed["counts"] == {"waiting": 1, "approved": 0, "rejected": 0}
        (summary,) = listed["tasks"]
        assert (summary["title"], summary["standing"], summary["connection_name"]) == ("Kept", "waiting", "Sales")
        read = client.get(f"{url}/{summary['id']}")
        assert read.status_code == 200, read.text
        task = read.json()

        # Reviewed, and then downloaded: alone, and as the connection's approved tasks.
        reviewed = client.put(f"{url}/{summary['id']}/review", json={"revision": 1, "decision": "approved"})
        assert reviewed.status_code == 200 and reviewed.json()["standing"] == "approved"
        alone = client.get(f"{url}/{summary['id']}/download")
        together = client.get(f"/api/workspaces/{team['workspace'].id}/connections/{connection.id}/tasks/download")
        for answer in (alone, together):
            assert answer.status_code == 200 and answer.headers["content-type"] == "application/zip"
            with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
                (folder,) = {name.split("/")[0] for name in archive.namelist() if "/" in name}
                assert folder == f"kept-{summary['id'][:8]}"
                assert archive.read(f"{folder}/solution/query.sql").decode().strip() == sql_for(outline)
                index = json.loads(archive.read("tasks.json"))
                assert [t["task"] for t in index["tasks"]] == [summary["id"]] and index["left_out"] == []

        # Gathered into a set, checked, frozen as version 1, and the version downloaded whole.
        sets = f"/api/workspaces/{team['workspace'].id}/task-sets"
        made = client.post(sets, json={"connection_id": str(connection.id), "name": "Baseline"}).json()
        one_set = f"{sets}/{made['id']}"
        assert client.put(f"{one_set}/tasks", json={"task_ids": [summary["id"]]}).json()["blockers"] == []
        (checked,) = client.get(f"{one_set}/check").json()["tasks"]
        assert (checked["readable"], checked["data_state"]) == (True, "unchanged")
        frozen = client.post(f"{one_set}/freeze", json={"note": "The first."})
        assert frozen.status_code == 201, frozen.text
        version = frozen.json()
        (held,) = version["items"]
        assert (held["revision"], held["result_fingerprint"], held["data_state"]) == (
            1,
            task["result_fingerprint"],
            "unchanged",
        )
        whole = client.get(f"{one_set}/versions/1/download")
        assert whole.status_code == 200, whole.text
        with zipfile.ZipFile(io.BytesIO(whole.content)) as archive:
            said = json.loads(archive.read("version.json"))
            folder = f"001-kept-{summary['id'][:8]}"
            assert archive.read(f"{folder}/solution/query.sql").decode().strip() == sql_for(outline)
        assert (said["task_set"], said["version"], said["fingerprint"]) == ("Baseline", 1, version["fingerprint"])
        assert said["tasks"] == [
            {
                "folder": folder,
                "task": summary["id"],
                "title": "Kept",
                "shape": outline.shape.value,
                "place": 1,
                "revision": 1,
                "content_sha256": held["content_fingerprint"],
                "result_sha256": task["result_fingerprint"],
                "snapshot": report.snapshot,
            }
        ]

        # The package's question is altered on disk after the version was frozen. Its result is as it was,
        # and still the version is no longer given: the task it holds is not the one that was frozen.
        (row,) = runs.tasks(db, run.id)
        (data / row.package / "question.md").write_text("Another question?\n")
        refused = client.get(f"{one_set}/versions/1/download")
        assert (refused.status_code, refused.json()["error"]["code"]) == (409, "version_incomplete")

    assert task["package_problem"] == "" and task["graph_problem"] == ""
    package = task["package"]
    assert (package["question"], package["sql"]) == (question_for(outline), sql_for(outline))
    assert package["total_rows"] == len(package["rows"]) > 0
    assert package["result_fingerprint"] == task["result_fingerprint"]
    assert [c["passed"] for c in package["checks"]] == [True] * 9
    assert package["solver_runs"] and package["solver_runs"][0]["outcome"].startswith("matches")
    assert package["outline"]["root"] == outline.root and task["tables"] == list(outline.tables)
    assert task["snapshot"] == report.snapshot == task["graph"]["snapshot"]
    # Read from the graph the task was made from: every table is as it was.
    assert [t["state"] for t in task["graph"]["tables"]] == ["unchanged"] * len(outline.tables)
    assert all(j["in_graph"] and j["usable"] for j in task["graph"]["joins"])
    assert len(task["graph"]["joins"]) == len(outline.joins)
