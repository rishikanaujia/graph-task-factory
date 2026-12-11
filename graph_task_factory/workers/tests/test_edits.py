"""The job that checks a person's edit: what it writes, in which order, and every way it ends.

The solver's model is scripted, the database is a small SQLite file, the graph
is a real one built from it, and the task's first revision is a real package
where a run would have put it.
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

from graph_task_factory.dal import cost, runs, task_edits, tasks
from graph_task_factory.dal.models import Connection, Task, TaskEdit
from graph_task_factory.engine.config import ModelSettings
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.graph import GraphStore, build_graph
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.solvers import Solved
from graph_task_factory.engine.stages.outline import OutlineOptions, draw_outlines
from graph_task_factory.engine.tests.conftest import sales_paths  # noqa: F401
from graph_task_factory.engine.tests.test_pipeline import sql_for
from graph_task_factory.utils import task_package
from graph_task_factory.utils.jobs import CHECK_EDIT, QUEUES, RUN_QUEUE
from graph_task_factory.utils.task_package import NOT_MEASURED, Check, TableState, TaskPackage
from graph_task_factory.workers import edits, stores
from graph_task_factory.workers.app import make_app
from graph_task_factory.workers.edits import EditClients, check_edit
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.tests.conftest import KEYS, NOW, Counted, usage_of

# An edit beyond any outline: the customers of one segment, counted.
GOV = "How many customers are in the government segment?"
GOV_SQL = "SELECT COUNT(*) FROM customers WHERE segment = 'GOV'"
REWORDED = "Reworded: what does the data show for this task?"
PATIENCE = task_edits.EditPatience()


class Model:
    """A scripted solver that answers by the question in its prompt, and finds nothing for any other."""

    provider = "scripted"

    def __init__(self, answers: dict[str, Any]) -> None:
        self.model, self.answers, self.prompts = "solver-model", dict(answers), []

    def generate(self, *, system: str, prompt: str, schema: type) -> Any:
        self.prompts.append(system + "\n" + prompt)
        answer = next((a for question, a in self.answers.items() if question in prompt), "SELECT 'no idea' AS answer")
        if callable(answer):
            answer = answer()
        if isinstance(answer, BaseException):
            raise answer
        return Solved(sql=answer)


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
    """A connection with a graph, and one accepted task drawn from an outline, its package on disk."""
    connection = make_connection()
    build_id = uuid.uuid4()
    source = ConnectionSettings(type=DatabaseType.SQLITE, database=str(sales_paths[0]))
    store_path = stores.store_path(settings.data_dir, connection.id, build_id)
    with connect(source) as connector:
        build_graph(connector, store_path, str(connection.id))
        with GraphStore.open(store_path) as store:
            drawn = draw_outlines(store, OutlineOptions(count=8)).outlines
        outline = next(o for o in drawn if set(o.tables) != {"customers"})
        result = connector.run(sql_for(outline), 500)

    run = runs.start(db, connection.id, build_id, {"count": 1}, 7, None, NOW)
    mine = runs.claim(db, run.id, NOW, runs.RunPatience())
    facets = (outline.shape.value, outline.facets.difficulty)
    runs.store_proposals(
        db, mine, NOW, [{"proposal": {}, "title": "T0", "shape": facets[0], "difficulty": facets[1]}], {}
    )
    (row,) = runs.pending_tasks(db, run.id)
    package = TaskPackage(
        id="r-001",
        title="T0",
        question="What does the data show for this task?",
        sql=sql_for(outline),
        dialect="sqlite",
        shape=facets[0],
        tables=tuple(TableState(name=t) for t in outline.tables),
        snapshot="s-1",
        facets=outline.facets.model_dump(mode="json"),
        columns=result.columns,
        rows=result.rows,
        checks=(Check(name="sql_runs", passed=True, detail="It ran."),),
        outline=outline.model_dump(mode="json"),
    )
    folder = stores.package_path(settings.data_dir, connection.id, run.id, row.id)
    task_package.write(folder, package)
    found = {"question": package.question, "package": stores.package_location(connection.id, run.id, row.id)}
    assert tasks.record_accepted(
        db, mine, row.id, NOW, found, tables=list(outline.tables), result_hash="h", snapshot="s-1"
    )
    task = tasks.by_run_task(db, [row.id])[row.id].task
    tasks.review(db, task, 1, "approved", "", "", None, NOW)
    runs.finish(db, mine, NOW, "finished")
    db.commit()
    return SimpleNamespace(
        connection=connection, build_id=build_id, source=source, task=task, outline=outline, first=folder, facets=facets
    )


def asked(db: Session, ready: SimpleNamespace, question: str = GOV, sql: str = GOV_SQL, at: datetime = NOW) -> TaskEdit:
    task = db.get(Task, ready.task.id)
    found = (task.current_revision, "Edited", question, sql, None, at, PATIENCE)
    edit = task_edits.start(db, task, *found, build_id=ready.build_id, asked={})
    db.commit()
    return edit


def check(
    ready: SimpleNamespace,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    edit: TaskEdit,
    clients: Any,
    at: datetime = NOW,
    **replaced: Any,
) -> bool:
    given = {"open_connector": lambda _settings: connect(ready.source), "resolve": resolve, "now": lambda: at}
    return check_edit(session_factory, edit.id, settings, clients, **(given | replaced))


def stored(db: Session, ready: SimpleNamespace, edit: TaskEdit) -> SimpleNamespace:
    db.expire_all()
    return SimpleNamespace(
        edit=db.get(TaskEdit, edit.id),
        task=db.get(Task, ready.task.id),
        revisions=task_edits.revisions(db, ready.task.id),
        folder=stores.existing_package(ready_data(ready), ready.connection.id, edit.id, ready.task.id),
    )


def ready_data(ready: SimpleNamespace) -> Path:
    """The data directory, found from where the first package is: <data>/packages/<connection>/<run>/<task>."""
    return ready.first.parents[3]


def test_a_passing_edit_is_packaged_before_its_revision_is_written(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    ready: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An edit beyond the outline that every check passes: the package is readable on disk at the moment the
    record is written, the task stands at revision 2, and nothing is measured that nobody measured."""
    edit = asked(db, ready)
    seen: list[bool] = []
    really = task_edits.accept

    def accept(db_: Session, edit_: TaskEdit, now: datetime, **found: Any) -> Any:
        folder = stores.package_at(settings.data_dir, found["package"])
        seen.append(task_package.read(folder).question == GOV)
        return really(db_, edit_, now, **found)

    monkeypatch.setattr(task_edits, "accept", accept)
    solver = Model({GOV: GOV_SQL})
    assert check(ready, session_factory, settings, edit, EditClients(solver), at=later(5))
    assert seen == [True]

    found = stored(db, ready, edit)
    assert (found.edit.status, found.edit.outcome, found.edit.revision, found.edit.finished_at) == (
        "passed",
        "accepted",
        2,
        later(5),
    )
    assert len(found.edit.checks) == 9 and all(
        c["passed"] and set(c) == {"name", "passed", "detail"} for c in found.edit.checks
    )
    assert [r["outcome"] for r in found.edit.solver_runs] and all("rows" not in r for r in found.edit.solver_runs)
    second = found.revisions[0]
    assert (second.number, second.shape, second.difficulty, second.tables, second.left_outline) == (
        2,
        NOT_MEASURED,
        NOT_MEASURED,
        ["customers"],
        True,
    )
    assert second.package == stores.package_location(ready.connection.id, edit.id, ready.task.id)
    assert (found.task.current_revision, found.task.title, found.task.shape) == (2, "Edited", NOT_MEASURED)
    assert tasks.one(db, ready.task.id).standing == "waiting"

    package = task_package.read(found.folder)
    assert (package.question, package.sql, package.outline, package.rows) == (GOV, GOV_SQL, None, ((20,),))
    assert package.provenance["origin"] == "edited" and package.provenance["edited_from"] == "r-001"
    assert package.provenance["solver"] == "scripted solver-model"
    assert second.result_hash == task_package.result_hash(package.columns, package.rows)
    # The first revision's package is as it was.
    assert task_package.read(ready.first).id == "r-001"
    # Only the question reached the model.
    assert solver.prompts and all(GOV in p and GOV_SQL not in p for p in solver.prompts)


def test_an_edit_that_keeps_the_sql_keeps_the_outline_and_what_was_measured(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """A reworded question over the same SQL: the outline is read from the first revision's package and stands."""
    edit = asked(db, ready, REWORDED, sql_for(ready.outline))
    assert check(ready, session_factory, settings, edit, EditClients(Model({REWORDED: sql_for(ready.outline)})))
    found = stored(db, ready, edit)
    second = found.revisions[0]
    assert (second.number, second.shape, second.difficulty, second.left_outline) == (2, *ready.facets, False)
    assert second.tables == list(ready.outline.tables)
    assert task_package.read(found.folder).outline == ready.outline.model_dump(mode="json")


def test_a_refused_edit_changes_nothing_and_keeps_the_checks_sentence(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The solvers do not reach the result: no package, no revision, the task as it was and still approved."""
    edit = asked(db, ready)
    assert check(ready, session_factory, settings, edit, EditClients(Model({})))
    found = stored(db, ready, edit)
    assert (found.edit.status, found.edit.failed_check, found.edit.revision) == ("refused", "solvers_agree", None)
    assert found.edit.outcome in ("ambiguous", "unsolved") and found.edit.reason == found.edit.checks[-1]["detail"]
    assert not found.edit.checks[-1]["passed"] and len(found.edit.solver_runs) == 3
    assert [r.number for r in found.revisions] == [1] and not found.folder.exists()
    assert (found.task.current_revision, found.task.title) == (1, "T0")
    assert tasks.one(db, ready.task.id).standing == "approved"

    # An edit a cheaper check refuses never reaches a model.
    solver = Model({GOV: GOV_SQL})
    personal = asked(db, ready, GOV, "SELECT email FROM customers WHERE segment = 'GOV'", at=later(1))
    assert check(ready, session_factory, settings, personal, EditClients(solver))
    refused = stored(db, ready, personal).edit
    assert (refused.status, refused.outcome, refused.failed_check) == (
        "refused",
        "rejected by the checks",
        "sql_uses_only_the_scope",
    )
    assert solver.prompts == [] and refused.solver_runs == []


def test_the_count_of_refused_edits_is_carried_into_the_revision_and_its_package(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Two edits the solvers refuse and one the scope check refuses, then one that passes: revision 2 and its
    package say three were refused before it, two of them by solver agreement."""
    for n in range(2):
        assert check(ready, session_factory, settings, asked(db, ready, at=later(n)), EditClients(Model({})))
    wrong = asked(db, ready, GOV, "SELECT email FROM customers WHERE segment = 'GOV'", at=later(3))
    assert check(ready, session_factory, settings, wrong, EditClients(Model({})))
    edit = asked(db, ready, at=later(4))
    assert check(ready, session_factory, settings, edit, EditClients(Model({GOV: GOV_SQL})), at=later(5))
    found = stored(db, ready, edit)
    assert (found.revisions[0].refused_before, found.revisions[0].refused_by_solvers) == (3, 2)
    provenance = task_package.read(found.folder).provenance
    assert (provenance["refused_before"], provenance["refused_by_solvers"]) == (3, 2)


def test_an_edit_whose_task_changed_while_it_was_checked_makes_no_revision_and_leaves_no_package(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """Every check passes, but the task is no longer at the revision the edit started from."""
    edit = asked(db, ready)

    def moved_then_answer() -> str:
        with session_factory() as other:
            other.get(Task, ready.task.id).current_revision = 7
            other.commit()
        return GOV_SQL

    assert not check(ready, session_factory, settings, edit, EditClients(Model({GOV: moved_then_answer})))
    found = stored(db, ready, edit)
    assert (found.edit.status, found.edit.outcome) == ("failed", "task_changed")
    assert [r.number for r in found.revisions] == [1] and not found.folder.exists()


def test_an_edit_is_checked_once_and_a_withdrawn_one_not_at_all(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """A second delivery of the same message finds nothing to claim; neither does one for an edit taken back."""
    edit = asked(db, ready)
    solver = Model({GOV: GOV_SQL})
    assert check(ready, session_factory, settings, edit, EditClients(solver))
    asked_once = len(solver.prompts)
    assert not check(ready, session_factory, settings, edit, EditClients(solver))
    assert len(solver.prompts) == asked_once and len(stored(db, ready, edit).revisions) == 2

    taken_back = asked(db, ready, at=later(1))
    assert task_edits.withdraw(db, taken_back, later(2))
    db.commit()
    assert not check(ready, session_factory, settings, taken_back, EditClients(solver))
    assert not check_edit(session_factory, uuid.uuid4(), settings, EditClients(solver))


@pytest.mark.parametrize("broken", ["package", "graph", "models", "connection", "unexpected"])
def test_an_edit_that_cannot_be_checked_fails_saying_why_and_changes_nothing(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    ready: SimpleNamespace,
    broken: str,
) -> None:
    """The starting revision's package is damaged, the graph is gone, the models cannot be set up, the
    database refuses, or something breaks: failed, never refused, with a sentence that quotes no value."""
    edit = asked(db, ready)
    clients: Any = EditClients(Model({GOV: GOV_SQL}))
    replaced: dict[str, Any] = {}
    if broken == "package":
        (ready.first / "question.md").unlink()
        said = "The package of revision 1, which this edit starts from, cannot be read."
    elif broken == "graph":
        store = stores.existing_store(settings.data_dir, ready.connection.id, ready.build_id)
        store.rename(store.with_name("gone"))
        said = "The graph this edit was to be checked against is no longer kept. Submit the edit again."
    elif broken == "models":

        def clients(_edit: TaskEdit) -> EditClients:
            raise LLMError("LITELLM_API_KEY is not set")

        said = "This runner's models could not be set up: LITELLM_API_KEY is not set."
    elif broken == "connection":
        replaced["resolve"] = lambda _host, _port: ["10.0.0.5"]
        said = ""
    else:

        def explode(_settings: ConnectionSettings) -> Any:
            raise RuntimeError("the value hunter2 was in here")

        replaced["open_connector"] = explode
        said = "The check failed in a way that was not expected. The details are in the runner's log."
    assert check(ready, session_factory, settings, edit, clients, **replaced)
    found = stored(db, ready, edit)
    wanted = "unexpected" if broken == "unexpected" else "could_not_be_checked"
    assert (found.edit.status, found.edit.outcome, found.edit.failed_check) == ("failed", wanted, "")
    assert found.edit.reason and (not said or found.edit.reason == said) and "hunter2" not in found.edit.reason
    assert [r.number for r in found.revisions] == [1] and found.task.current_revision == 1
    assert not found.folder.exists()
    # It is not counted as refused: no check refused it.
    assert task_edits.refused_since_last_revision(db, ready.task.id) == (0, 0)


def test_an_edit_is_checked_with_the_models_it_names_and_only_its_two_roles_are_set_up() -> None:
    """The solver and the describer the edit was started with, at this runner's addresses; an author that
    could not be set up is no concern of an edit's. A provider that is not one cannot be used."""
    env = {"OLLAMA_BASE_URL": "http://models.test:11434", "DEFAULT_PROVIDER": "ollama", "AUTHOR_PROVIDER": "litellm"}
    model_settings = ModelSettings.from_env(env)
    named = {"solver": {"provider": "ollama", "model": "small"}, "describer": {"provider": "ollama", "model": "small"}}
    made = edits.clients_of(model_settings, TaskEdit(asked={"models": {**named, "author": {"provider": "x"}}}))
    assert (made.solver.provider, made.solver.model) == ("ollama", "small") and made.describer is made.solver
    own = edits.clients_of(model_settings, TaskEdit(asked={}))
    assert own.solver.model == model_settings.for_role(edits.Role.SOLVER).model
    with pytest.raises(LLMError, match="cannot be used"):
        edits.clients_of(
            model_settings, TaskEdit(asked={"models": {"solver": {"provider": "elsewhere", "model": "m"}}})
        )


def test_the_edit_job_has_a_name_is_the_runners_and_has_a_time_limit() -> None:
    """Sent by name to the runs queue, and stopped outright a little after its record is given up on."""
    app = make_app(WorkerSettings(database_url="unused", queue_url="memory://"))
    assert CHECK_EDIT in app.tasks and QUEUES[CHECK_EDIT] == RUN_QUEUE
    assert app.conf.task_routes[CHECK_EDIT] == {"queue": "runs"} and app.tasks[CHECK_EDIT].time_limit == 930


def test_a_re_validation_makes_a_revision_recorded_as_re_validated_with_the_result_the_sql_returns_now(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """The task's own question and SQL, checked again after its data moved: the new revision holds the new
    result, its package says it was re-validated, and the history says why it became current."""
    before = task_package.read(ready.first)
    with sqlite3.connect(ready.source.database) as changed:
        changed.execute("DELETE FROM orders WHERE rowid % 7 = 0")
        changed.execute("DELETE FROM customers WHERE rowid % 11 = 0")
    task = db.get(Task, ready.task.id)
    found = (1, before.title, before.question, before.sql, None, NOW, PATIENCE)
    edit = task_edits.start(db, task, *found, build_id=ready.build_id, asked={}, kind="revalidation")
    db.commit()
    answering = EditClients(Model({before.question: before.sql}))
    assert check(ready, session_factory, settings, edit, answering, at=later(5))
    after = stored(db, ready, edit)
    second = after.revisions[0]
    assert (after.edit.status, after.edit.kind, second.number, second.left_outline) == (
        "passed",
        "revalidation",
        2,
        False,
    )
    package = task_package.read(after.folder)
    assert package.provenance["origin"] == "revalidated" and package.provenance["edited_from"] == "r-001"
    assert (package.question, package.sql) == (before.question, before.sql)
    assert package.outline == before.outline and second.shape == before.shape
    assert [(h.revision, h.why) for h in task_edits.history(db, task.id)][0] == (2, "revalidated")


def test_what_an_edit_asked_the_solver_is_counted_whether_it_passed_or_was_refused(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, ready: SimpleNamespace
) -> None:
    """A passing edit and one the solvers refuse each have a line of their own, with every request in it. An
    edit a cheaper check refuses asked no model, and has none. A limit already reached does not stop an edit
    that was submitted: it is one task and runs to its end."""
    cost.set_price(db, "scripted", "solver-model", "1000", "0", "admin command", NOW - timedelta(days=1))
    cost.set_limit(db, ready.connection.workspace_id, "0", None, NOW)
    db.commit()
    passing, solver = asked(db, ready), Counted(Model({GOV: GOV_SQL}), "solver-model")
    assert check(ready, session_factory, settings, passing, EditClients(solver), at=later(5))
    (line,) = usage_of(db, "edit", passing.id)
    assert stored(db, ready, passing).edit.status == "passed"
    assert (line.requests, line.prompt_tokens, line.cost) == (
        solver.usage.requests,
        1000 * line.requests,
        line.requests,
    )
    assert (line.workspace_id, line.connection_id) == (ready.connection.workspace_id, ready.connection.id)

    refused, unsure = asked(db, ready, REWORDED, GOV_SQL, at=later(6)), Counted(Model({}), "solver-model")
    assert check(ready, session_factory, settings, refused, EditClients(unsure), at=later(7))
    assert stored(db, ready, refused).edit.status == "refused"
    assert [u.requests for u in usage_of(db, "edit", refused.id)] == [
        unsure.usage.requests
    ] and unsure.usage.requests > 0

    cheap, never = (
        asked(db, ready, GOV, "SELECT email FROM customers WHERE segment = 'GOV'", at=later(8)),
        Counted(Model({}), "solver-model"),
    )
    assert check(ready, session_factory, settings, cheap, EditClients(never), at=later(9))
    assert usage_of(db, "edit", cheap.id) == [] and never.usage.requests == 0
