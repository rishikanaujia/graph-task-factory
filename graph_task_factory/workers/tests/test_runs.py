"""The job that carries out a run: what it stores as it goes, how it carries on, and every way it can end.

The models are scripted, the database is a small SQLite file, and the graph is
a real one built from it into the place a build would have put it.
"""

from __future__ import annotations

import json
import stat
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import cost, runs
from graph_task_factory.dal import tasks as task_records
from graph_task_factory.dal.models import Connection, Run, RunTask
from graph_task_factory.engine.config import ModelSettings, Provider, RoleModel
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.graph import build_graph
from graph_task_factory.engine.llm import ScriptedLLM
from graph_task_factory.engine.llm.base import Role
from graph_task_factory.engine.llm.offered import Offered
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.stages.author import Written
from graph_task_factory.engine.stages.outline import Outline
from graph_task_factory.engine.tests.conftest import sales_paths  # noqa: F401
from graph_task_factory.engine.tests.test_pipeline import intent, question_for, solver_for, tried_outlines, written
from graph_task_factory.utils import task_package
from graph_task_factory.utils.jobs import BUILD_GRAPH, QUEUES, RUN_QUEUE, RUN_TASKS, TEST_CONNECTION
from graph_task_factory.workers import runs as job
from graph_task_factory.workers import stores
from graph_task_factory.workers.app import make_app
from graph_task_factory.workers.runs import RunClients, clients_of, report_models, report_offers, run_run
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.spending import COULD_NOT_BE_READ, Spending
from graph_task_factory.workers.tests.conftest import KEYS, NOW, Counted, usage_of

# One filter per outline, so that a draft written to its outline passes: these tests are about the steps of a run.
ASKED = {
    "count": 3,
    "shapes": ["filter", "join", "aggregate", "ranking"],
    "max_joins": 3,
    "repairs": 2,
    "max_filters": 1,
}
LATER = NOW + timedelta(minutes=10)


class Killed(BaseException):
    """Stands in for a runner that dies: nothing catches it, so nothing is written about how the run ended."""


class Author:
    """A scripted author whose answers can also be things that happen: a callable is called for its answer,
    and an exception of any kind is raised."""

    provider, model = "scripted", "author-model"

    def __init__(self, answers: list[Any]) -> None:
        self.answers, self.calls = list(answers), 0

    def generate(self, *, system: str, prompt: str, schema: type) -> Any:
        self.calls += 1
        answer = self.answers.pop(0)
        if callable(answer):
            answer = answer()
        if isinstance(answer, BaseException):
            raise answer
        return answer


def resolve(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


@pytest.fixture
def settings(tmp_path: Path) -> WorkerSettings:
    return WorkerSettings(database_url="unused", secrets_private_key=KEYS[1], data_dir=tmp_path / "data")


@pytest.fixture
def ready(
    db: Session,
    make_connection: Callable[..., Connection],
    settings: WorkerSettings,
    sales_paths: tuple[Path, Path],  # noqa: F811
) -> SimpleNamespace:
    """A connection with a graph where a build would have put it, a queued run of three tasks, and the
    outlines that run will draw."""
    connection = make_connection()
    build_id = uuid.uuid4()
    source = ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))
    path = stores.store_path(settings.data_dir, connection.id, build_id)
    with connect(source) as connector:
        build_graph(connector, path, str(connection.id))
    # The outlines a run proposes are those the trial keeps, from the graph the build made.
    outlines = tried_outlines((sales_paths[0], path), 8)
    solver = solver_for(tried_outlines((sales_paths[0], path), 16))
    run = runs.start(db, connection.id, build_id, dict(ASKED), 7, None, NOW)
    db.commit()
    return SimpleNamespace(connection=connection, build_id=build_id, source=source, run=run, o=outlines, solver=solver)


def clients(ready: SimpleNamespace, author: Any, designer: ScriptedLLM | None = None) -> RunClients:
    designer = designer or ScriptedLLM([intent("One"), intent("Two"), intent("Three")], model="designer-model")
    return RunClients(designer=designer, author=author, solver=ready.solver)


def carry_out(
    ready: SimpleNamespace,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    with_clients: RunClients,
    at: datetime = NOW,
) -> bool:
    return run_run(
        session_factory,
        ready.run.id,
        settings,
        with_clients,
        open_connector=lambda _settings: connect(ready.source),
        resolve=resolve,
        now=lambda: at,
        beat_seconds=None,
    )


def stored(db: Session, ready: SimpleNamespace) -> tuple[Run, list[RunTask]]:
    db.expire_all()
    return db.get(Run, ready.run.id), runs.tasks(db, ready.run.id)


def refused(outline: Outline) -> Written:
    """A draft the checks refuse: its SQL reads a table that is not there."""
    return Written(question=question_for(outline), sql="SELECT nothing FROM nowhere")


def test_a_run_is_stored_as_it_goes_and_its_accepted_tasks_are_packaged(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Three tasks: accepted, accepted after one repair, and never written. Each is in its row with every
    attempt; the accepted ones are packages at paths made of ids; no row holds a result."""
    author = Author([written(ready.o[0]), refused(ready.o[1]), written(ready.o[1]), LLMError("no answer that fits")])
    assert carry_out(ready, session_factory, settings, clients(ready, author))

    run, tasks = stored(db, ready)
    assert (run.status, run.stage, run.stopped, run.finished_at) == ("finished", "working", "", NOW)
    assert run.models == {
        "designer": {"provider": "scripted", "model": "designer-model"},
        "author": {"provider": "scripted", "model": "author-model"},
        "solver": {"provider": "scripted", "model": "solver-model"},
    }
    assert run.found["proposed"] == 3 and run.found["outlines_drawn"] >= 3 and run.found["refused"] == []
    assert [(t.place, t.title, t.status) for t in tasks] == [
        (1, "One", "accepted"),
        (2, "Two", "accepted"),
        (3, "Three", "not written"),
    ]
    assert [(t.shape, t.difficulty) for t in tasks] == [(o.shape.value, o.facets.difficulty) for o in ready.o[:3]]
    one, two, three = tasks
    assert one.question == question_for(ready.o[0]) and one.failed_check == "" and len(one.attempts) == 1
    assert [c["passed"] for c in one.attempts[0]["checks"]] == [True] * 9
    assert one.attempts[0]["solver_runs"][0]["outcome"].startswith("matches")
    assert len(two.attempts) == 2 and two.attempts[0]["checks"][-1]["passed"] is False
    assert (three.failed_check, three.reason, three.package) == (
        "the author gave no usable answer",
        "no answer that fits",
        None,
    )
    assert three.attempts == [
        {"question": None, "sql": None, "error": "no answer that fits", "checks": [], "solver_runs": []}
    ]

    for task in (one, two):
        assert task.package == f"packages/{ready.connection.id}/{run.id}/{task.id}"
        package = task_package.read(settings.data_dir / task.package)
        assert (package.question, package.title) == (task.question, task.title)
        assert package.sql == task.attempts[-1]["sql"] and package.rows
        assert package.provenance["author"] == "scripted author-model"
        # A result is in the package and nowhere in the platform database.
        kept = json.dumps([task.attempts, task.advisory])
        assert '"rows"' not in kept and '"data"' not in kept
        assert not any(str(value) in kept for row in package.rows for value in row if len(str(value)) > 3)
    # Each accepted row became a task with its first revision, and only those did.
    became = task_records.by_run_task(db, [t.id for t in tasks])
    assert set(became) == {one.id, two.id}
    for row in (one, two):
        entry, package = became[row.id], task_package.read(settings.data_dir / row.package)
        assert (entry.task.title, entry.task.shape, entry.standing) == (row.title, row.shape, "waiting")
        assert entry.task.tables == [t.name for t in package.tables]
        assert (entry.revision.number, entry.revision.package) == (1, row.package)
        assert entry.revision.snapshot == package.snapshot
        assert entry.revision.result_hash == task_package.result_hash(package.columns, package.rows)
    folder = settings.data_dir / "packages"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((folder / str(ready.connection.id) / str(run.id)).stat().st_mode) == 0o700


def test_a_run_killed_after_proposing_carries_on_without_asking_the_designer_again(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The runner dies at its first task. The proposals are stored; carrying on works them and proposes nothing."""
    with pytest.raises(Killed):
        carry_out(ready, session_factory, settings, clients(ready, Author([Killed()])))
    run, tasks = stored(db, ready)
    assert (run.status, run.stage) == ("running", "working") and [t.status for t in tasks] == ["pending"] * 3
    assert runs.as_read(run, LATER, settings.run_patience) == runs.INTERRUPTED

    designer = ScriptedLLM([])
    author = Author([written(o) for o in ready.o[:3]])
    assert carry_out(ready, session_factory, settings, clients(ready, author, designer), at=LATER)
    run, tasks = stored(db, ready)
    assert designer.calls == [] and author.calls == 3
    assert run.status == "finished" and [(t.title, t.status) for t in tasks] == [
        ("One", "accepted"),
        ("Two", "accepted"),
        ("Three", "accepted"),
    ]


def test_a_run_killed_between_tasks_carries_on_and_leaves_decided_tasks_alone(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """One task decided, the second in flight when the runner dies: the first is not touched again, the second
    is worked from its start."""
    with pytest.raises(Killed):
        carry_out(ready, session_factory, settings, clients(ready, Author([written(ready.o[0]), Killed()])))
    _, tasks = stored(db, ready)
    assert [t.status for t in tasks] == ["accepted", "pending", "pending"]
    first_package = (settings.data_dir / tasks[0].package / "task.toml").read_text()

    # A run that is still heard from is not taken: carrying on is only for one that has gone silent.
    assert not carry_out(ready, session_factory, settings, clients(ready, Author([])), at=NOW + timedelta(seconds=30))

    author = Author([written(ready.o[1]), written(ready.o[2])])
    assert carry_out(ready, session_factory, settings, clients(ready, author, ScriptedLLM([])), at=LATER)
    run, tasks = stored(db, ready)
    assert author.calls == 2 and run.status == "finished"
    assert [(t.status, t.decided_at) for t in tasks] == [("accepted", NOW), ("accepted", LATER), ("accepted", LATER)]
    assert (settings.data_dir / tasks[0].package / "task.toml").read_text() == first_package


def test_a_package_is_on_disk_before_its_task_says_accepted_and_a_leftover_one_is_replaced(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    ready: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner dies after writing a package and before recording the task. The task is still pending, so it
    is worked again, and the package left behind does not stand in the way."""
    decide, seen = runs.decide_task, []

    def dies_at_the_first(db_: Session, run: Run, task_id: uuid.UUID, now: datetime, status: str, **found: Any) -> bool:
        there = (settings.data_dir / found["package"] / "expected" / "result.json").is_file()
        seen.append((status, there))
        if len(seen) == 1:
            raise Killed
        return decide(db_, run, task_id, now, status, **found)

    monkeypatch.setattr(job.runs, "decide_task", dies_at_the_first)
    with pytest.raises(Killed):
        carry_out(ready, session_factory, settings, clients(ready, Author([written(ready.o[0])])))
    _, tasks = stored(db, ready)
    assert seen == [("accepted", True)] and tasks[0].status == "pending" and tasks[0].package is None
    assert task_records.by_run_task(db, [tasks[0].id]) == {}, "the runner died before the write: no task either"
    left = settings.data_dir / stores.package_location(ready.connection.id, ready.run.id, tasks[0].id)
    assert left.is_dir()
    (left / "from-the-attempt-that-died").write_text("x")

    author = Author([written(o) for o in ready.o[:3]])
    assert carry_out(ready, session_factory, settings, clients(ready, author), at=LATER)
    _, tasks = stored(db, ready)
    assert [t.status for t in tasks] == ["accepted"] * 3 and seen == [("accepted", True)] * 4
    assert not (left / "from-the-attempt-that-died").exists()
    assert task_package.read(left).question == tasks[0].question


def test_a_run_asked_to_stop_stops_before_its_next_attempt_and_keeps_what_was_decided(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Cancelling is asked for while the second task's first draft is being written. That draft is refused, and
    the author is not asked to repair it: the task stays undecided and the first is kept."""

    def cancelling() -> Written:
        with session_factory() as other:
            runs.cancel(other, other.get(Run, ready.run.id), NOW, settings.run_patience)
            other.commit()
        return refused(ready.o[1])

    author = Author([written(ready.o[0]), cancelling])
    assert carry_out(ready, session_factory, settings, clients(ready, author))
    run, tasks = stored(db, ready)
    assert author.calls == 2
    assert (run.status, run.stopped) == ("cancelled", "Cancelled. The tasks already decided are kept.")
    assert [t.status for t in tasks] == ["accepted", "pending", "pending"]
    assert runs.to_carry_on(db, LATER, settings.run_patience) == []


def test_an_author_that_keeps_failing_stops_the_run_with_the_reason(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Three tasks in a row with no usable answer: the run fails and says why. No other model was asked instead."""
    author = Author([LLMError("The model gateway refused the key")] * 3)
    assert carry_out(ready, session_factory, settings, clients(ready, author))
    run, tasks = stored(db, ready)
    assert run.status == "failed"
    assert run.stopped == "The run was stopped: the author failed 3 times in a row: The model gateway refused the key."
    assert [t.status for t in tasks] == ["not written"] * 3 and ready.solver.calls == []


def test_a_designer_that_cannot_be_used_fails_the_run_before_any_task(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """No proposal: the run fails with the designer's error, and what proposing found is kept."""
    designer = ScriptedLLM([LLMError("Ollama could not be reached")] * 5)
    assert carry_out(ready, session_factory, settings, clients(ready, Author([]), designer))
    run, tasks = stored(db, ready)
    assert run.status == "failed" and "the designer failed 3 times in a row" in run.stopped and tasks == []
    assert run.stage == "working" and len(run.found["not_answered"]) == 3


def test_outlines_the_designer_refuses_are_kept_with_its_reason(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The first outline is refused: it is recorded with why, and the run's tasks are the next three."""
    no = intent("No").model_copy(update={"would_anyone_ask": False, "reason": "Nobody counts these."})
    designer = ScriptedLLM([no, intent("One"), intent("Two"), intent("Three")])
    author = Author([written(o) for o in ready.o[1:4]])
    assert carry_out(ready, session_factory, settings, clients(ready, author, designer))
    run, tasks = stored(db, ready)
    assert run.found["refused"] == [{"outline": ready.o[0].describe(), "reason": "Nobody counts these."}]
    assert [t.status for t in tasks] == ["accepted"] * 3
    # Each outline was tried against the database before the designer saw it; any dropped is kept with why.
    assert run.found["tried"] is True
    assert all(o["reason"].startswith("Tried against the database:") for o in run.found["dropped_when_tried"])


def test_a_run_taken_up_elsewhere_writes_nothing_more(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """While this job waits on the author, the run is claimed again as if it had gone silent. This job's task
    is refused, it says the run was not its own, and how the run ends is left to the other."""

    def taken() -> Written:
        with session_factory() as other:
            assert runs.claim(other, ready.run.id, LATER, settings.run_patience) is not None
            other.commit()
        return written(ready.o[0])

    assert not carry_out(ready, session_factory, settings, clients(ready, Author([taken])))
    run, tasks = stored(db, ready)
    assert (run.status, run.finished_at) == ("running", None) and [t.status for t in tasks] == ["pending"] * 3


def test_a_run_whose_graph_is_gone_or_is_another_connections_fails_and_asks_no_model(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    ready: SimpleNamespace,
    make_connection: Callable[..., Connection],
) -> None:
    """The store was removed by later builds, or was built from another connection: the run fails with that."""
    designer = ScriptedLLM([])
    other = make_connection(name="Another")
    theirs = stores.store_path(settings.data_dir, other.id, ready.build_id)
    stores.existing_store(settings.data_dir, ready.connection.id, ready.build_id).rename(theirs)
    assert carry_out(ready, session_factory, settings, clients(ready, Author([]), designer))
    run, _ = stored(db, ready)
    assert (run.status, run.stopped) == ("failed", "The graph this run reads is no longer kept. Start a new run.")

    again = runs.start(db, other.id, ready.build_id, dict(ASKED), 7, None, NOW)
    db.commit()
    wrong = SimpleNamespace(**(vars(ready) | {"run": again}))
    assert carry_out(wrong, session_factory, settings, clients(ready, Author([]), designer))
    db.expire_all()
    assert db.get(Run, again.id).stopped == "The graph this run reads was not built from this connection."
    assert designer.calls == []


def test_a_runner_with_no_data_directory_or_an_unreadable_password_fails_the_run(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Neither is this run's fault, and neither is left as a run that never ends."""
    nowhere = WorkerSettings(database_url="unused", secrets_private_key=KEYS[1])
    assert carry_out(ready, session_factory, nowhere, clients(ready, Author([])))
    run, _ = stored(db, ready)
    assert run.status == "failed" and "nowhere to read graphs" in run.stopped

    again = runs.start(db, ready.connection.id, ready.build_id, dict(ASKED), 7, None, NOW)
    db.commit()
    no_key = WorkerSettings(database_url="unused", secrets_private_key="", data_dir=settings.data_dir)
    other = SimpleNamespace(**(vars(ready) | {"run": again}))
    assert carry_out(other, session_factory, no_key, clients(ready, Author([])))
    db.expire_all()
    assert "Enter the connection's password again" in db.get(Run, again.id).stopped


def test_the_runner_reports_each_roles_model_by_name_and_never_its_address_or_key(
    db: Session, session_factory: sessionmaker[Session]
) -> None:
    """What the API reads before a run: provider, model, and whether prompts stay on this machine."""
    models = ModelSettings(
        default_provider=Provider.OLLAMA,
        local_llm_model="small",
        litellm_base_url="https://gateway.example",
        litellm_api_key="a-model-key",
        roles={Role.AUTHOR: RoleModel(provider=Provider.LITELLM, model="large")},
    )
    report_models(session_factory, models, NOW)
    said = {m.role: (m.provider, m.model, m.local) for m in runs.models(db).values()}
    assert said == {
        "designer": ("ollama", "small", True),
        "author": ("litellm", "large", False),
        "solver": ("ollama", "small", True),
        "describer": ("ollama", "small", True),
    }
    everything = repr([vars(m) for m in runs.models(db).values()])
    assert "gateway.example" not in everything and "a-model-key" not in everything


def test_a_connections_packages_go_with_its_graphs_and_a_path_is_made_of_ids(settings: WorkerSettings) -> None:
    """Removing a connection's files removes both folders; another connection's are left."""
    mine, theirs, run_id, task_id = (uuid.uuid4() for _ in range(4))
    for connection_id in (mine, theirs):
        stores.store_path(settings.data_dir, connection_id, run_id).mkdir()
        path = stores.package_path(settings.data_dir, connection_id, run_id, task_id)
        assert path == settings.data_dir / "packages" / str(connection_id) / str(run_id) / str(task_id)
        assert not path.exists()
        path.mkdir()
    stores.remove_connection(settings.data_dir, mine)
    assert not (settings.data_dir / "packages" / str(mine)).exists()
    assert not (settings.data_dir / "stores" / str(mine)).exists()
    assert (settings.data_dir / "packages" / str(theirs) / str(run_id) / str(task_id)).is_dir()
    with pytest.raises(stores.NoDataDirectory):
        stores.package_path(None, mine, run_id, task_id)


def test_the_run_job_has_a_name_and_a_queue_of_its_own(settings: WorkerSettings) -> None:
    """The API sends it by name; only a runner takes the runs queue."""
    app = make_app(WorkerSettings(database_url="unused", queue_url="memory://"))
    assert RUN_TASKS in app.tasks and QUEUES[RUN_TASKS] == RUN_QUEUE == "runs"
    assert app.conf.task_routes[RUN_TASKS] == {"queue": "runs"}
    # A run has no time limit, its own or one set for every job; a test and a build still have.
    assert app.tasks[RUN_TASKS].time_limit is None and app.conf.task_time_limit is None
    assert app.tasks[TEST_CONNECTION].time_limit and app.tasks[BUILD_GRAPH].time_limit


def test_a_runner_whose_models_cannot_be_set_up_fails_the_run_with_the_setting_that_is_missing(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The gateway is chosen and has no address: the run fails and says which setting, and is not left queued."""
    app = make_app(
        WorkerSettings(database_url="unused", queue_url="memory://", data_dir=settings.data_dir),
        session_factory=session_factory,
        model_settings=ModelSettings(default_provider=Provider.LITELLM, litellm_default_model="large"),
    )
    app.tasks[RUN_TASKS].apply(args=[str(ready.run.id)])
    run, _ = stored(db, ready)
    assert run.status == "failed"
    assert run.stopped == "This runner's models could not be set up: LITELLM_BASE_URL is not set."


def test_the_runner_lists_what_each_provider_offers_and_keeps_why_one_could_not_be_listed(
    db: Session, session_factory: sessionmaker[Session]
) -> None:
    """Names, whether each provider is local, and a provider's failure as a sentence. Listed again, replaced."""
    listed = [
        Offered(Provider.LITELLM, (), "The model gateway did not answer in time."),
        Offered(Provider.OLLAMA, ("small", "smaller")),
    ]
    report_offers(session_factory, ModelSettings(), NOW, list_offered=lambda _settings: listed)
    said = {o.provider: (o.local, o.models, o.problem, o.reported_at) for o in runs.offers(db).values()}
    assert said == {
        "litellm": (False, [], "The model gateway did not answer in time.", NOW),
        "ollama": (True, ["small", "smaller"], "", NOW),
    }
    report_offers(
        session_factory, ModelSettings(), LATER, list_offered=lambda _s: [Offered(Provider.LITELLM, ("big",))]
    )
    db.expire_all()
    again = runs.offers(db)
    assert (again["litellm"].models, again["litellm"].problem, again["litellm"].reported_at) == (["big"], "", LATER)
    assert again["ollama"].models == ["small", "smaller"], "a provider not listed this time keeps its last record"


def test_a_run_uses_the_models_it_was_started_with_at_this_runners_addresses(ready: SimpleNamespace) -> None:
    """The run names a model for each role; the runner's settings say where the providers are. A run that
    names none, from before runs did, uses the runner's own."""
    here = ModelSettings(default_provider=Provider.OLLAMA, local_llm_model="small", ollama_base_url="http://here:11434")
    ready.run.asked = ready.run.asked | {
        "models": {
            "author": {"provider": "ollama", "model": "another"},
            "solver": {"provider": "ollama", "model": "third"},
        }
    }
    clients = clients_of(here, ready.run)
    assert (clients.designer.model, clients.author.model, clients.solver.model) == ("small", "another", "third")
    assert clients.as_data()["author"] == {"provider": "ollama", "model": "another"}
    ready.run.asked = {k: v for k, v in ready.run.asked.items() if k != "models"}
    assert clients_of(here, ready.run).author.model == "small"


def test_a_run_whose_model_cannot_be_set_up_fails_and_no_other_model_does_its_work(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The run names the gateway for its author and this runner has no gateway: the run fails with the name of
    what is missing. The runner's own local model, which could have answered, is not used in its place."""
    ready.run.asked = ready.run.asked | {"models": {"author": {"provider": "litellm", "model": "large"}}}
    db.merge(ready.run)
    db.commit()
    here = ModelSettings(default_provider=Provider.OLLAMA, local_llm_model="small")
    made: list[str] = []

    def chosen(run: Run) -> RunClients:
        made.append("asked")
        return clients_of(here, run)

    assert carry_out(ready, session_factory, settings, chosen)  # type: ignore[arg-type]
    run, tasks = stored(db, ready)
    assert made == ["asked"] and tasks == []
    assert (run.status, run.stage) == ("failed", "proposing")
    assert run.stopped == "This runner's models could not be set up: LITELLM_BASE_URL is not set."
    assert run.models == {}, "no model is recorded as having carried it out: none did"


def counted(ready: SimpleNamespace, author: Any) -> RunClients:
    """The run's models, each counting its requests: 1,000 tokens sent and 100 received for each."""
    designer = ScriptedLLM([intent("One"), intent("Two"), intent("Three")])
    return RunClients(
        designer=Counted(designer, "designer-model"),
        author=Counted(author, "author-model"),
        solver=Counted(ready.solver, "solver-model"),
    )


def test_what_a_run_asked_its_models_is_written_as_it_goes_and_costed_at_the_price_in_force(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Proposing, then three tasks: a line for each model asked in each stretch. The author's model has a price
    and so a cost; the others' cost is not known. Every request made is in a line, once."""
    cost.set_price(db, "scripted", "author-model", "2", "10", "admin command", NOW - timedelta(days=1))
    db.commit()
    author = Author([written(ready.o[0]), refused(ready.o[1]), written(ready.o[1]), written(ready.o[2])])
    with_clients = counted(ready, author)
    moments = iter(NOW + timedelta(seconds=n) for n in range(1000))
    made = {"open_connector": lambda _settings: connect(ready.source), "resolve": resolve, "beat_seconds": None}
    assert run_run(session_factory, ready.run.id, settings, with_clients, now=lambda: next(moments), **made)

    lines = usage_of(db, "run", ready.run.id)
    assert {(line.workspace_id, line.connection_id) for line in lines} == {
        (ready.connection.workspace_id, ready.connection.id)
    }
    first = lines[0]
    assert (first.model, first.requests, first.prompt_tokens, first.cost) == ("designer-model", 3, 3000, None)
    by_model = {m: sum(line.requests for line in lines if line.model == m) for m in {line.model for line in lines}}
    assert by_model == {
        "designer-model": with_clients.designer.usage.requests,
        "author-model": with_clients.author.usage.requests,
        "solver-model": with_clients.solver.usage.requests,
    }
    assert by_model["author-model"] == author.calls == 4
    # One stretch for each task after proposing: the author was asked in three of them.
    authored = [line for line in lines if line.model == "author-model"]
    assert [line.requests for line in authored] == [1, 2, 1]
    assert [line.cost for line in authored] == [
        cost.cost_of(cost.price_at(db, "scripted", "author-model", NOW), n * 1000, n * 100) for n in (1, 2, 1)
    ]
    month = cost.spent(db, ready.connection.workspace_id, *cost.month_of(NOW))
    assert (
        month.cost == sum(line.cost for line in authored)
        and month.unpriced == by_model["designer-model"] + by_model["solver-model"]
    )


def test_a_run_killed_half_way_and_carried_on_has_every_request_counted_once(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Killed in its second task, then carried on by another runner with clients of its own: what the first
    runner asked is not counted again, and what the second asks is added."""
    first = counted(ready, Author([written(ready.o[0]), Killed()]))
    with pytest.raises(Killed):
        carry_out(ready, session_factory, settings, first)
    before = sum(line.requests for line in usage_of(db, "run", ready.run.id))
    assert before == first.designer.usage.requests + first.author.usage.requests + first.solver.usage.requests
    second = counted(ready, Author([written(ready.o[1]), written(ready.o[2])]))
    assert carry_out(ready, session_factory, settings, second, at=LATER)
    after = sum(line.requests for line in usage_of(db, "run", ready.run.id))
    assert second.designer.usage.requests == 0, "the proposals were kept: the designer is not asked again"
    assert after - before == second.author.usage.requests + second.solver.usage.requests


def test_a_run_stops_before_its_next_task_when_the_months_limit_is_reached_and_keeps_what_it_decided(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Every model priced, and a limit the first task's cost passes: the second task is not begun, the author is
    asked once, and the run ends as stopped, saying the limit and that it can be carried on."""
    for model in ("designer-model", "author-model", "solver-model"):
        cost.set_price(db, "scripted", model, "1000", "0", "admin command", NOW - timedelta(days=1))
    cost.set_limit(db, ready.connection.workspace_id, "4.5", None, NOW)
    db.commit()
    author = Author([written(ready.o[0]), written(ready.o[1]), written(ready.o[2])])
    assert carry_out(ready, session_factory, settings, counted(ready, author))
    run, tasks = stored(db, ready)
    assert author.calls == 1
    assert [t.status for t in tasks] == ["accepted", "pending", "pending"]
    assert run.status == job.STOPPED and run.finished_at == NOW
    assert run.stopped.startswith(
        "Stopped before its next task. This workspace's limit for the month is 4.50 USD, and "
    )
    assert run.stopped.endswith("the run can be carried on from here when the limit allows.")
    assert runs.to_carry_on(db, LATER, settings.run_patience) == [], "it is not carried on by itself"
    assert not runs.unfinished(run), "a stopped run does not hold its connection's place"
    spent = cost.spent(db, ready.connection.workspace_id, *cost.month_of(NOW))
    assert spent.cost >= 4.5 and spent.complete


def test_under_a_limit_a_run_whose_model_has_no_price_stops_before_any_model_is_asked(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Its cost could not be counted against the limit, so nothing is asked: not even the designer. With no
    limit the same run goes ahead."""
    cost.set_limit(db, ready.connection.workspace_id, "100", None, NOW)
    db.commit()
    author = Author([written(ready.o[0])])
    with_clients = counted(ready, author)
    assert carry_out(ready, session_factory, settings, with_clients)
    run, tasks = stored(db, ready)
    assert (run.status, tasks, author.calls, with_clients.designer.usage.requests) == (job.STOPPED, [], 0, 0)
    assert run.stopped.startswith(
        "Stopped before any task was proposed. This workspace has a monthly limit, and no price"
    )
    assert "scripted author-model" in run.stopped and run.stopped.endswith(
        "No model was asked. The run can be carried on when the limit allows."
    )
    assert usage_of(db, "run", ready.run.id) == []


def test_work_stops_when_what_the_month_has_cost_cannot_be_read(ready: SimpleNamespace) -> None:
    """The limit fails closed: a platform database that cannot be asked stops the work, with a sentence that
    holds nothing of the error."""
    from sqlalchemy.exc import OperationalError

    def broken() -> Any:
        raise OperationalError("SELECT secret", {}, Exception("postgresql://user:hunter2@host"))

    of = {"workspace_id": uuid.uuid4(), "connection_id": uuid.uuid4(), "kind": "run", "record_id": uuid.uuid4()}
    spending = Spending(broken, [Counted(ScriptedLLM([]), "m")], currency="USD", now=lambda: NOW, **of)
    assert spending.stops() == COULD_NOT_BE_READ and "hunter2" not in spending.stops()
