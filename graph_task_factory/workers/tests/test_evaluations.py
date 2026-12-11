"""The job that carries out an evaluation: what it stores as it goes, how it carries on, and every way it ends.

The solvers' models are scripted, the database is a small SQLite file, the
graph is a real one built from it, and the version's packages are real
packages where a run would have put them.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import cost, evaluations, runs, task_sets, tasks
from graph_task_factory.dal.evaluations import Figures, Progress
from graph_task_factory.dal.models import Connection, Evaluation
from graph_task_factory.engine.config import ModelSettings
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.graph import build_graph
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.solvers import Solved, SolverKind
from graph_task_factory.engine.tests.conftest import sales_paths  # noqa: F401
from graph_task_factory.utils import task_package
from graph_task_factory.utils.jobs import EVALUATE, QUEUES, RUN_QUEUE
from graph_task_factory.utils.task_package import Check, TableState, TaskPackage
from graph_task_factory.workers import evaluations as job
from graph_task_factory.workers import stores
from graph_task_factory.workers.app import make_app
from graph_task_factory.workers.evaluations import Solver, run_evaluation, solvers_of
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.tests.conftest import KEYS, NOW, Counted, usage_of

# Three tasks: a question, its reference SQL and the table it reads.
TASKS = [
    ("How many orders were placed by Phone?", "SELECT COUNT(*) FROM orders WHERE channel = 'Phone'", "orders"),
    ("How many regions are there?", "SELECT COUNT(*) FROM regions", "regions"),
    ("How many customers are in the GOV segment?", "SELECT COUNT(*) FROM customers WHERE segment = 'GOV'", "customers"),
]
PHONE, REGIONS, GOV = (question for question, _, _ in TASKS)
RIGHT = {question: sql for question, sql, _ in TASKS}
NAMED = [
    {"show": "schema only", "provider": "ollama", "model": "small"},
    {"show": "grounded", "provider": "ollama", "model": "large"},
]


class Killed(BaseException):
    """Stands in for a runner that dies: nothing catches it, so nothing is written about how it ended."""


class Model:
    """A scripted model that answers by the question in its prompt. An answer may be SQL, a callable that
    gives SQL, or something to raise."""

    provider = "scripted"

    def __init__(self, model: str, answers: dict[str, Any]) -> None:
        self.model, self.answers, self.prompts = model, dict(answers), []

    def generate(self, *, system: str, prompt: str, schema: type) -> Any:
        self.prompts.append(system + "\n" + prompt)
        answer = next(a for question, a in self.answers.items() if question in prompt)
        if callable(answer) and not isinstance(answer, type):
            answer = answer()
        if isinstance(answer, BaseException):
            raise answer
        return Solved(sql=answer)

    def asked(self, question: str) -> int:
        return sum(question in prompt for prompt in self.prompts)


def resolve(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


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
    """A connection with a graph, three accepted and approved tasks with their packages on disk, a frozen
    version of them, and a queued evaluation of that version by two solvers."""
    connection = make_connection()
    build_id = uuid.uuid4()
    source = ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))
    with connect(source) as connector:
        build_graph(connector, stores.store_path(settings.data_dir, connection.id, build_id), str(connection.id))
        results = [connector.run(sql, 500) for _, sql, _ in TASKS]

    run = runs.start(db, connection.id, build_id, {"count": 3}, 7, None, NOW)
    mine = runs.claim(db, run.id, NOW, runs.RunPatience())
    proposals = [{"proposal": {}, "title": f"T{i}", "shape": "aggregate", "difficulty": "easy"} for i in range(3)]
    runs.store_proposals(db, mine, NOW, proposals, {})
    facts, folders, made = [], [], []
    for row, (question, sql, table), result in zip(runs.pending_tasks(db, run.id), TASKS, results, strict=True):
        package = TaskPackage(
            id=f"r-{row.place:03d}",
            title=row.title,
            question=question,
            sql=sql,
            dialect="sqlite",
            shape="aggregate",
            tables=(TableState(name=table, rows=1),),
            snapshot="s-1",
            facets={"joins": 0, "difficulty": "easy"},
            columns=result.columns,
            rows=result.rows,
            checks=(Check(name="sql_runs", passed=True, detail="It ran."),),
        )
        folder = stores.package_path(settings.data_dir, connection.id, run.id, row.id)
        task_package.write(folder, package)
        found = {"question": question, "package": stores.package_location(connection.id, run.id, row.id)}
        hashed = task_package.result_hash(package.columns, package.rows)
        assert tasks.record_accepted(db, mine, row.id, NOW, found, tables=[table], result_hash=hashed, snapshot="s-1")
        task = tasks.by_run_task(db, [row.id])[row.id].task
        tasks.review(db, task, 1, "approved", "", "", None, NOW)
        facts.append(task_sets.Frozen(task.id, hashed, task_package.content_hash(package), "unchanged"))
        folders.append(folder)
        made.append(task)
    runs.finish(db, mine, NOW, "finished")
    a_set = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, a_set, [t.id for t in made], None, NOW)
    version = task_sets.freeze(db, a_set, "", facts, None, NOW)
    evaluation = evaluations.start(db, connection.id, version.id, build_id, NAMED, None, NOW)
    db.commit()
    return SimpleNamespace(
        connection=connection,
        build_id=build_id,
        source=source,
        database=sales_paths[0],
        folders=folders,
        version=version,
        evaluation=evaluation,
    )


def solvers(first: dict[str, Any] | None = None, second: dict[str, Any] | None = None) -> list[Solver]:
    """The evaluation's two solvers, each right about everything unless told otherwise."""
    return [
        Solver(SolverKind.SCHEMA_ONLY, Model("small", RIGHT | (first or {}))),
        Solver(SolverKind.GROUNDED, Model("large", RIGHT | (second or {}))),
    ]


def carry_out(
    ready: SimpleNamespace,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    with_solvers: Any,
    at: datetime = NOW,
) -> bool:
    return run_evaluation(
        session_factory,
        ready.evaluation.id,
        settings,
        with_solvers,
        open_connector=lambda _settings: connect(ready.source),
        resolve=resolve,
        now=lambda: at,
        beat_seconds=None,
    )


def stored(db: Session, ready: SimpleNamespace) -> SimpleNamespace:
    db.expire_all()
    evaluation = db.get(Evaluation, ready.evaluation.id)
    return SimpleNamespace(
        evaluation=evaluation,
        tasks=[(t.place, t.status) for t in evaluations.tasks(db, evaluation.id)],
        attempts=evaluations.attempts(db, evaluation.id),
        figures=evaluations.figures(db, [evaluation])[evaluation.id],
        progress=evaluations.progress(db, [evaluation.id])[evaluation.id],
    )


def test_each_solver_attempts_each_task_once_and_the_result_decides(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """One solver returns each expected result. The other returns another result for one task and writes a
    statement that is refused for another. Every attempt is kept with its SQL, what it was shown and which
    model wrote it; no rows are kept, and no model is shown anything of a task but its question."""
    another = "SELECT COUNT(*) FROM regions WHERE region_cd = 'NO'"
    made = solvers(second={REGIONS: another, GOV: "DELETE FROM customers"})
    assert carry_out(ready, session_factory, settings, made)

    found = stored(db, ready)
    assert (found.evaluation.status, found.evaluation.stage, found.evaluation.stopped) == ("finished", "working", "")
    assert found.tasks == [(1, "judged"), (2, "judged"), (3, "judged")]
    assert found.figures == [Figures(3, 3), Figures(1, 3)]
    assert found.progress == Progress(3, judged=3, not_judged=0, pending=0)
    assert [(a.place, a.solver, a.solved, a.outcome.split(":")[0]) for a in found.attempts] == [
        (1, 0, True, "exact"),
        (1, 1, True, "exact"),
        (2, 0, True, "exact"),
        (2, 1, False, "a different result"),
        (3, 0, True, "exact"),
        (3, 1, False, "refused"),
    ]
    wrong = found.attempts[3]
    assert (wrong.sql, wrong.provider, wrong.model) == (another, "scripted", "large")
    assert wrong.shown and isinstance(wrong.covered, bool)
    # The statement that was refused did not run.
    with connect(ready.source) as connector:
        assert connector.run("SELECT COUNT(*) FROM customers", 5).rows[0][0] > 0

    for solver in made:
        assert [solver.client.asked(q) for q in (PHONE, REGIONS, GOV)] == [1, 1, 1]
        # A model wrote the reference SQL itself here, but none was shown it, or a count from a result.
        assert not any("COUNT(*)" in prompt or "FROM orders" in prompt for prompt in solver.client.prompts)


def test_a_task_whose_data_has_changed_is_not_judged_and_no_solver_is_asked_about_it(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The reference no longer returns its recorded result. A solver with the right SQL would have been
    counted as failing; the task is left out of every figure, with why."""
    with sqlite3.connect(ready.database) as changed:
        changed.execute("DELETE FROM orders WHERE channel = 'Phone' AND rowid % 2 = 0")
    made = solvers()
    assert carry_out(ready, session_factory, settings, made)

    found = stored(db, ready)
    assert found.evaluation.status == "finished"
    assert found.tasks == [(1, "not_judged"), (2, "judged"), (3, "judged")]
    assert evaluations.tasks(db, found.evaluation.id)[0].reason.startswith("Its data has changed")
    assert found.figures == [Figures(2, 2), Figures(2, 2)]
    assert found.progress == Progress(3, judged=2, not_judged=1, pending=0)
    assert [solver.client.asked(PHONE) for solver in made] == [0, 0]


@pytest.mark.parametrize("damage", ["question", "sql", "missing"])
def test_a_package_altered_since_freezing_fails_the_evaluation_before_any_model_is_asked(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    ready: SimpleNamespace,
    damage: str,
) -> None:
    """An altered question, altered SQL, or a package that is gone: nothing is stored and nothing is asked.
    The reason names the task by its place and quotes nothing of the package."""
    folder = ready.folders[1]
    if damage == "question":
        (folder / "question.md").write_text("How many secret things are there?\n")
    elif damage == "sql":
        (folder / "solution" / "query.sql").write_text("SELECT 42\n")
    else:
        (folder / "task.toml").unlink()
    made = solvers()
    assert carry_out(ready, session_factory, settings, made)

    found = stored(db, ready)
    assert (found.evaluation.status, found.evaluation.stage) == ("failed", "checking")
    assert found.evaluation.stopped.startswith("This version cannot be evaluated whole: the package of task 2 ")
    assert "secret" not in found.evaluation.stopped and "42" not in found.evaluation.stopped
    assert found.tasks == [] and found.attempts == []
    assert all(solver.client.prompts == [] for solver in made)


def test_an_evaluation_killed_half_way_carries_on_and_asks_nothing_twice(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The runner dies while the second solver is at the second task. Taken up again, the evaluation asks only
    what it has no answer to, and ends as it would have."""
    first = solvers(second={REGIONS: Killed()})
    with pytest.raises(Killed):
        carry_out(ready, session_factory, settings, first)
    half = stored(db, ready)
    assert (half.evaluation.status, half.tasks) == ("running", [(1, "judged"), (2, "judged"), (3, "pending")])
    assert [(a.place, a.solver) for a in half.attempts] == [(1, 0), (1, 1), (2, 0)]
    assert evaluations.as_read(half.evaluation, later(121), runs.RunPatience()) == "interrupted"

    second = solvers()
    assert carry_out(ready, session_factory, settings, second, at=later(121))
    found = stored(db, ready)
    assert found.evaluation.status == "finished"
    assert found.figures == [Figures(3, 3), Figures(3, 3)]
    assert [second[0].client.asked(q) for q in (PHONE, REGIONS, GOV)] == [0, 0, 1]
    assert [second[1].client.asked(q) for q in (PHONE, REGIONS, GOV)] == [0, 1, 1]
    # What was decided before the runner died is as it was decided then.
    assert [a.decided_at for a in found.attempts[:3]] == [NOW, NOW, NOW]


def test_an_evaluation_asked_to_stop_stops_before_its_next_question_and_keeps_what_was_decided(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Cancelling is asked for while the first solver is at the first task."""

    def cancel_then_answer() -> str:
        with session_factory() as other:
            evaluations.cancel(other, other.get(Evaluation, ready.evaluation.id), NOW, runs.RunPatience())
            other.commit()
        return RIGHT[PHONE]

    made = solvers(first={PHONE: cancel_then_answer})
    assert carry_out(ready, session_factory, settings, made)
    found = stored(db, ready)
    assert (found.evaluation.status, found.evaluation.stopped) == (
        "cancelled",
        "Cancelled. What was already decided is kept.",
    )
    assert [(a.place, a.solver, a.solved) for a in found.attempts] == [(1, 0, True)]
    assert made[1].client.prompts == []
    assert not carry_out(ready, session_factory, settings, solvers(), at=later(500))


def test_a_model_that_gives_no_answer_three_times_running_stops_the_evaluation(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """One task with no answer is a task not solved. Three in a row is a model that cannot be used: the
    evaluation fails and says which, so its figures are not read as that model's."""
    down = LLMError("the model could not be reached")
    made = solvers(second={PHONE: down, REGIONS: down, GOV: down})
    assert carry_out(ready, session_factory, settings, made)
    found = stored(db, ready)
    assert found.evaluation.status == "failed"
    assert "scripted large gave no answer 3 times in a row" in found.evaluation.stopped
    assert [(a.solved, a.outcome.split(":")[0]) for a in found.attempts if a.solver == 1] == [(False, "no answer")] * 3

    # One task without an answer, between two with: not solved, and the evaluation goes to its end.
    again = evaluations.start(db, ready.connection.id, ready.version.id, ready.build_id, NAMED, None, later(1))
    db.commit()
    ready.evaluation = again
    assert carry_out(ready, session_factory, settings, solvers(second={REGIONS: down}), at=later(2))
    found = stored(db, ready)
    assert (found.evaluation.status, found.figures) == ("finished", [Figures(3, 3), Figures(2, 3)])


def test_an_evaluation_whose_graph_is_gone_or_whose_models_cannot_be_set_up_fails_and_asks_nothing(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Each with its reason; an evaluation that failed is not taken up again."""

    def cannot(_evaluation: Evaluation) -> list[Solver]:
        raise LLMError("LITELLM_API_KEY is not set")

    assert carry_out(ready, session_factory, settings, cannot)
    found = stored(db, ready)
    assert (found.evaluation.status, found.evaluation.stopped) == (
        "failed",
        "This runner's models could not be set up: LITELLM_API_KEY is not set.",
    )
    assert not carry_out(ready, session_factory, settings, solvers())

    again = evaluations.start(db, ready.connection.id, ready.version.id, uuid.uuid4(), NAMED, None, later(1))
    db.commit()
    ready.evaluation = again
    made = solvers()
    assert carry_out(ready, session_factory, settings, made)
    found = stored(db, ready)
    assert found.evaluation.status == "failed" and "no longer kept" in found.evaluation.stopped
    assert all(solver.client.prompts == [] for solver in made)


def test_an_evaluation_taken_up_elsewhere_writes_nothing_more(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """While this job waits on a model the evaluation goes silent and is claimed again. This job's next write
    does not count, and it does not say how the evaluation ended."""

    def taken_meanwhile() -> str:
        with session_factory() as other:
            assert evaluations.claim(other, ready.evaluation.id, later(500), runs.RunPatience()) is not None
            other.commit()
        return RIGHT[PHONE]

    assert not carry_out(ready, session_factory, settings, solvers(first={PHONE: taken_meanwhile}))
    found = stored(db, ready)
    assert (found.evaluation.status, found.attempts) == ("running", [])


def test_solvers_are_the_models_the_evaluation_names_at_this_runners_addresses(ready: SimpleNamespace) -> None:
    """Each solver's way of showing and model; two that name one model share a client. A way of showing or a
    provider that is not one cannot be set up, and no other is used."""
    model_settings = ModelSettings.from_env({"OLLAMA_BASE_URL": "http://models.test:11434"})
    made = solvers_of(model_settings, Evaluation(solvers=[*NAMED, {**NAMED[0], "show": "schema with values"}]))
    assert [(s.kind, s.client.provider, s.client.model) for s in made] == [
        (SolverKind.SCHEMA_ONLY, "ollama", "small"),
        (SolverKind.GROUNDED, "ollama", "large"),
        (SolverKind.SCHEMA_WITH_VALUES, "ollama", "small"),
    ]
    assert made[0].client is made[2].client
    for wrong in ({**NAMED[0], "show": "everything"}, {**NAMED[0], "provider": "elsewhere"}, {"show": "grounded"}):
        with pytest.raises(LLMError, match="cannot be used"):
            solvers_of(model_settings, Evaluation(solvers=[wrong]))


def test_the_evaluation_job_has_a_name_and_is_the_runners_and_a_package_is_found_only_by_ids(
    settings: WorkerSettings,
) -> None:
    """Sent by name to the runs queue, with no time limit; a record that is not three ids names no package."""
    app = make_app(WorkerSettings(database_url="unused", queue_url="memory://"))
    assert EVALUATE in app.tasks and QUEUES[EVALUATE] == RUN_QUEUE
    assert app.conf.task_routes[EVALUATE] == {"queue": "runs"} and app.tasks[EVALUATE].time_limit is None
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    inside, data = f"{a}/{b}", settings.data_dir
    assert stores.package_at(data, f"packages/{inside}/{c}") == data / "packages" / inside / str(c)
    for wrong in ("", f"packages/{inside}", f"packages/{inside}/../{c}", f"elsewhere/{inside}/{c}"):
        assert stores.package_at(data, wrong) is None
    assert stores.package_at(data, f"/packages/{inside}/{c}") is None


def counted_solvers() -> list[Solver]:
    """The two solvers, each counting its requests: 1,000 tokens sent and 100 received for each."""
    return [Solver(s.kind, Counted(s.client, s.client.model)) for s in solvers()]


def test_what_an_evaluation_asked_its_solvers_is_written_task_by_task(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Three tasks and two solvers: six requests, each in a line of the evaluation's, with a cost only for the
    model that has a price."""
    cost.set_price(db, "scripted", "small", "1", "0", "admin command", NOW - timedelta(days=1))
    db.commit()
    made = counted_solvers()
    assert carry_out(ready, session_factory, settings, made)
    lines = usage_of(db, "evaluation", ready.evaluation.id)
    assert (
        sorted((line.model, line.requests, line.prompt_tokens) for line in lines)
        == [("large", 1, 1000)] * 3 + [("small", 1, 1000)] * 3
    )
    assert {line.model: line.cost for line in lines} == {"large": None, "small": cost.amount("0.001", "")}
    assert {(line.workspace_id, line.connection_id) for line in lines} == {
        (ready.connection.workspace_id, ready.connection.id)
    }


def test_an_evaluation_stops_before_its_next_task_when_the_months_limit_is_reached(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """A limit that the first task's attempts pass: both solvers finish that task, the second is not begun, and
    the evaluation ends as stopped with what it decided kept."""
    for model in ("small", "large"):
        cost.set_price(db, "scripted", model, "1000", "0", "admin command", NOW - timedelta(days=1))
    cost.set_limit(db, ready.connection.workspace_id, "1.5", None, NOW)
    db.commit()
    made = counted_solvers()
    assert carry_out(ready, session_factory, settings, made)
    found = stored(db, ready)
    assert [(a.place, a.solver) for a in found.attempts] == [(1, 0), (1, 1)]
    assert found.evaluation.status == job.STOPPED
    assert found.evaluation.stopped.startswith(
        "Stopped before its next task. This workspace's limit for the month is 1.50 USD"
    )
    assert found.evaluation.stopped.endswith("the evaluation can be carried on from here when the limit allows.")
    assert [s.client.usage.requests for s in made] == [1, 1]
    assert evaluations.to_carry_on(db, later(500), runs.RunPatience()) == []


def test_an_evaluation_keeps_marked_columns_names_from_the_models_when_the_workspace_says_so(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The question about customers shows each solver that table, whose email column is marked as personal
    data. With the workspace's setting off the column is named to them; with it on, as it stands when the
    evaluation is taken up, it is not."""
    from graph_task_factory.dal import workspace_settings
    from graph_task_factory.utils.personal_data import PersonalDataSettings

    workspace_settings.set_personal_data(
        db, ready.connection.workspace_id, PersonalDataSettings(hide_names=True), None, NOW
    )
    db.commit()
    made = solvers()
    assert carry_out(ready, session_factory, settings, made)
    about_customers = [p for solver in made for p in solver.client.prompts if GOV in p]
    assert about_customers and all("Table customers:" in p for p in about_customers)
    assert not any("email" in p for p in about_customers)
