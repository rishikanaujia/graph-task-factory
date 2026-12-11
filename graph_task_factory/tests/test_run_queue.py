"""A run, from the API to a runner and back, through a real queue.

The API adds the run and sends its id to Redis; a Celery worker on the runs
queue takes it and carries it out with the engine itself, on a real graph of a
small SQLite database, with scripted models. So the job's name, its queue, the
form of its message and the runner's set-up are tested as they run.

Needs GTF_TEST_REDIS_URL as well as the platform test database; skipped without.
"""

from __future__ import annotations

import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from celery.contrib.testing.worker import start_worker
from celery.signals import task_postrun, worker_ready
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds, runs, task_edits, task_sets
from graph_task_factory.dal.models import Task
from graph_task_factory.dal.testing import database, db, session_factory  # noqa: F401
from graph_task_factory.engine.config import ModelSettings, Provider
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import GraphStore, build_graph
from graph_task_factory.engine.llm import ScriptedLLM
from graph_task_factory.engine.llm.offered import Offered
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.solvers import Solved, SolverKind
from graph_task_factory.engine.stages.outline import OutlineOptions, draw_outlines
from graph_task_factory.engine.tests.conftest import sales_paths  # noqa: F401
from graph_task_factory.engine.tests.test_pipeline import intent, solver_for, written
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import DOWNLOAD_HEADER, get_db
from graph_task_factory.server.jobs import CeleryJobs
from graph_task_factory.server.tests.conftest import ORIGIN, SEALING_KEYS, person, settings, team  # noqa: F401
from graph_task_factory.utils import task_package
from graph_task_factory.utils.jobs import CHECK_EDIT, EVALUATE, QUEUES, RUN_TASKS
from graph_task_factory.utils.personal_data import PersonalDataSettings
from graph_task_factory.workers import stores
from graph_task_factory.workers.app import make_app
from graph_task_factory.workers.edits import EditClients
from graph_task_factory.workers.evaluations import Solver
from graph_task_factory.workers.runs import RunClients
from graph_task_factory.workers.settings import WorkerSettings


class AnswersByQuestion:
    """A scripted solver's model: answers with the SQL set for the question in its prompt."""

    provider = "scripted"

    def __init__(self, model: str, answers: dict[str, str]) -> None:
        self.model, self.answers = model, answers

    def generate(self, *, system: str, prompt: str, schema: type) -> Any:
        return Solved(sql=next(sql for question, sql in self.answers.items() if question in prompt))


REDIS_URL = os.environ.get("GTF_TEST_REDIS_URL", "")

pytestmark = pytest.mark.skipif(not REDIS_URL, reason="set GTF_TEST_REDIS_URL to run the test that needs a queue")


def test_a_run_started_through_the_api_is_carried_out_by_a_runner(
    db: Session,  # noqa: F811
    session_factory: sessionmaker[Session],  # noqa: F811
    settings,  # noqa: ANN001, F811
    team: dict,  # noqa: F811
    sales_paths: tuple[Path, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    """The runner that starts says which models it uses; a run asked for through the API is then taken from the
    runs queue, decided task by task, and read back through the API with its package on disk."""
    data = tmp_path / "data"
    source = ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))
    mark = uuid.uuid4().hex
    queues = {name: f"gtf-test-{mark}-{queue}" for name, queue in QUEUES.items()}
    held: dict[str, Any] = {}
    workers = make_app(
        WorkerSettings(database_url="unused", secrets_private_key=SEALING_KEYS[1], queue_url=REDIS_URL, data_dir=data),
        session_factory=session_factory,
        run_options={
            "clients": lambda: held["clients"],
            "open_connector": lambda _settings: connect(source),
            "resolve": lambda _host, _port: ["93.184.216.34"],
            "beat_seconds": None,
        },
        evaluation_options={
            "solvers": lambda _evaluation: held["solvers"],
            "open_connector": lambda _settings: connect(source),
            "resolve": lambda _host, _port: ["93.184.216.34"],
            "beat_seconds": None,
        },
        edit_options={
            "clients": lambda _edit: held["edit"],
            "open_connector": lambda _settings: connect(source),
            "resolve": lambda _host, _port: ["93.184.216.34"],
        },
        offer_options={"list_offered": lambda _settings: [Offered(Provider.OLLAMA, ("small",))]},
        model_settings=ModelSettings(default_provider=Provider.OLLAMA, local_llm_model="small"),
    )
    workers.conf.task_routes = {name: {"queue": queue} for name, queue in queues.items()}
    runner = {"pool": "solo", "perform_ping_check": False, "queues": [queues[RUN_TASKS]], "shutdown_timeout": 30}
    done = threading.Event()

    evaluated, checked = threading.Event(), threading.Event()

    def finished(task=None, **_: object) -> None:  # noqa: ANN001
        if task is not None and task.name == RUN_TASKS:
            done.set()
        if task is not None and task.name == EVALUATE:
            evaluated.set()
        if task is not None and task.name == CHECK_EDIT:
            checked.set()

    task_postrun.connect(finished, weak=False)
    jobs = CeleryJobs(REDIS_URL, queues)
    app = create_app(settings, session_factory=lambda: db, jobs=jobs)  # type: ignore[arg-type]
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app, headers={"Origin": ORIGIN, DOWNLOAD_HEADER: "1"}) as client:
            client.post("/api/auth/sign-in", json={"email": "editor@example.com", "password": "a long enough password"})
            added = client.post(
                f"/api/workspaces/{team['workspace'].id}/connections",
                json={
                    "name": "Sales",
                    "type": "postgresql",
                    "host": "93.184.216.34",
                    "port": 5432,
                    "database": "sales",
                    "account": "reader",
                    "password": "the-sales-password-17",
                },
            )
            assert added.status_code == 201, added.text
            connection_id = uuid.UUID(added.json()["id"])
            url = f"/api/workspaces/{team['workspace'].id}/connections/{connection_id}/runs"
            assert client.get(f"{url}/readiness").json()["code"] == "no_runner"

            # The connection's graph, where a build would have put it, and the build's record.
            now = datetime.now(UTC)
            build = builds.start(db, connection_id, ["orders"], None, now, builds.BuildPatience())
            with connect(source) as connector:
                build_graph(connector, stores.store_path(data, connection_id, build.id), str(connection_id))
            report = {"counts": {"tables": 4}, "personal_data_settings": PersonalDataSettings().as_data()}
            builds.finish(
                db, builds.claim(db, build.id, now), now, "succeeded", snapshot="s-1", report=report, decisions={}
            )
            db.commit()
            with GraphStore.open(stores.existing_store(data, connection_id, build.id)) as store:
                outlines = draw_outlines(store, OutlineOptions(count=8, seed=7)).outlines
                solver = solver_for(draw_outlines(store, OutlineOptions(count=16, seed=7)).outlines)
            held["clients"] = RunClients(
                designer=ScriptedLLM([intent("One"), intent("Two")], model="designer-model"),
                author=ScriptedLLM([written(outlines[0]), written(outlines[1])], model="author-model"),
                solver=solver,
            )

            # A runner starts: it reports its models, and finds no run to take up. Celery's test
            # worker does not announce that it is ready, so the test does, as a real one would.
            with start_worker(workers, **runner) as started_runner:
                worker_ready.send(sender=started_runner)
            db.expire_all()
            ready = client.get(f"{url}/readiness").json()
            assert ready["can_start"] is True, ready
            assert {r["role"]: (r["provider"], r["model"], r["local"]) for r in ready["roles"]}["author"] == (
                "ollama",
                "small",
                True,
            )

            started = client.post(
                url, json={"count": 2, "shapes": ["filter", "join", "aggregate", "ranking"], "seed": 7}
            )
            assert started.status_code == 202, started.text
            with start_worker(workers, **runner):
                assert done.wait(timeout=60), "no runner carried the run out"
            db.expire_all()
            run = client.get(f"{url}/{started.json()['id']}").json()

            # The two accepted tasks are approved, gathered and frozen; the version is then evaluated by one
            # solver whose model writes each task's own SQL, and by one that always writes something else.
            base = f"/api/workspaces/{team['workspace'].id}"
            task_ids = [uuid.UUID(t["id"]) for t in client.get(f"{base}/tasks").json()["tasks"]]
            for task_id in task_ids:
                approved = client.put(f"{base}/tasks/{task_id}/review", json={"revision": 1, "decision": "approved"})
                assert approved.status_code == 200, approved.text
            a_set = task_sets.create(db, connection_id, "Baseline", "", None, now)
            task_sets.add(db, a_set, task_ids, None, now)
            facts, answers = [], {}
            for entry in task_sets.items(db, a_set.id):
                package = task_package.read(data / entry.revision.package)
                answers[package.question] = package.sql
                hashed = task_package.result_hash(package.columns, package.rows)
                facts.append(task_sets.Frozen(entry.task.id, hashed, task_package.content_hash(package), "unchanged"))
            task_sets.freeze(db, a_set, "", facts, None, now)
            db.commit()
            held["solvers"] = [
                Solver(SolverKind.GROUNDED, AnswersByQuestion("right", answers)),
                Solver(SolverKind.SCHEMA_ONLY, AnswersByQuestion("wrong", dict.fromkeys(answers, "SELECT 'no'"))),
            ]
            asked = [
                {"show": "grounded", "provider": "ollama", "model": "small"},
                {"show": "schema only", "provider": "ollama", "model": "small"},
            ]
            version = f"{base}/task-sets/{a_set.id}/versions/1"
            assert client.get(f"{version}/evaluation-form").json()["can_start"] is True
            begun = client.post(f"{version}/evaluations", json={"solvers": asked})
            assert begun.status_code == 202, begun.text
            with start_worker(workers, **runner):
                assert evaluated.wait(timeout=60), "no runner carried the evaluation out"
            db.expire_all()
            evaluation = client.get(f"{base}/evaluations/{begun.json()['id']}").json()
            exported = client.get(f"{base}/evaluations/{begun.json()['id']}/download").json()

            # A person's edit of the first task, sent by name as the API sends it: the runner checks it and the
            # task takes a second revision. The frozen version still holds the first. The route itself reads
            # the task's package through the reader, which this test does not run; its own tests cover it.
            edited = db.get(Task, task_ids[0])
            reworded = "Asked another way: what does the data show here?"
            before = task_package.read(data / task_edits.revision(db, edited.id, 1).package)
            held["edit"] = EditClients(AnswersByQuestion("right", {reworded: before.sql}))
            found = (1, "Reworded", reworded, before.sql, None, datetime.now(UTC), task_edits.EditPatience())
            edit = task_edits.start(db, edited, *found, build_id=build.id)
            db.commit()
            jobs.send(CHECK_EDIT, str(edit.id))
            with start_worker(workers, **runner):
                assert checked.wait(timeout=60), "no runner checked the edit"
            db.expire_all()
    finally:
        task_postrun.disconnect(finished)

    assert (run["status"], run["stopped"]) == ("finished", "")
    assert [(t["title"], t["status"], t["packaged"]) for t in run["tasks"]] == [
        ("One", "accepted", True),
        ("Two", "accepted", True),
    ]
    assert {m["role"]: m["model"] for m in run["models"]}["author"] == "author-model"
    for shown, task in zip(run["tasks"], runs.tasks(db, uuid.UUID(run["id"])), strict=True):
        assert task_package.read(data / task.package).question == shown["question"]

    # The evaluation: both tasks judged; the solver that wrote each task's SQL solved both, the other neither.
    assert (evaluation["status"], evaluation["stopped"]) == ("finished", "")
    assert (evaluation["tasks"], evaluation["judged"], evaluation["not_judged"]) == (2, 2, 0)
    assert [(s["show"], s["solved"], s["attempted"]) for s in evaluation["solvers"]] == [
        ("grounded", 2, 2),
        ("schema only", 0, 2),
    ]
    assert [a["model"] for a in exported["results"][0]["attempts"]] == ["right", "wrong"]
    assert all(question not in str(exported) for question in answers)

    # The edit: passed, and the task stands at its second revision with the package the runner wrote.
    assert (edit.status, edit.revision, edited.current_revision, edited.title) == ("passed", 2, 2, "Reworded")
    second = task_edits.revision(db, edited.id, 2)
    assert task_package.read(data / second.package).question == reworded
    assert [i.revision_number for i in task_sets.version_items(db, task_sets.version(db, a_set.id, 1).id)] == [1, 1]
