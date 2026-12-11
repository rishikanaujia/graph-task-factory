"""An evaluation's life: started once, claimed once, stored as it goes, never decided twice."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from graph_task_factory.dal import evaluations
from graph_task_factory.dal.evaluations import AlreadyEvaluating, EvaluationError, Figures, Progress
from graph_task_factory.dal.models import Connection, Evaluation, TaskSet, TaskSetVersion, Workspace
from graph_task_factory.dal.runs import RunPatience

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PATIENCE = RunPatience()
SOLVERS = [
    {"show": "schema only", "provider": "ollama", "model": "small"},
    {"show": "grounded", "provider": "ollama", "model": "small"},
]
FOUND = {
    "solved": True,
    "outcome": "exact",
    "sql": "SELECT 1",
    "shown": ["orders"],
    "covered": True,
    "provider": "ollama",
    "model": "small",
}


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def version(db: Session) -> TaskSetVersion:
    workspace = Workspace(name="Analytics", created_at=NOW)
    db.add(workspace)
    db.flush()
    connection = Connection(
        workspace_id=workspace.id,
        name="Warehouse",
        type="postgresql",
        host="db.example.com",
        port=5432,
        database="shop",
        account="reader",
        sealed_password=b"sealed",
        key_fingerprint="0123456789abcdef",
        created_at=NOW,
        changed_at=NOW,
    )
    db.add(connection)
    db.flush()
    a_set = TaskSet(connection_id=connection.id, name="Baseline", created_at=NOW, changed_at=NOW)
    db.add(a_set)
    db.flush()
    made = TaskSetVersion(
        set_id=a_set.id, number=1, set_name="Baseline", fingerprint="f" * 64, task_count=3, frozen_at=NOW
    )
    db.add(made)
    db.commit()
    made.connection_id = connection.id  # type: ignore[attr-defined]
    return made


def started(db: Session, version: TaskSetVersion, at: datetime = NOW, solvers: list[dict] | None = None) -> Evaluation:
    connection = version.connection_id  # type: ignore[attr-defined]
    return evaluations.start(db, connection, version.id, connection, solvers or SOLVERS, None, at)


def working(db: Session, version: TaskSetVersion, tasks: int = 3) -> Evaluation:
    """An evaluation claimed, with its tasks stored."""
    claimed = evaluations.claim(db, started(db, version).id, NOW, PATIENCE)
    assert claimed is not None and evaluations.store_tasks(db, claimed, NOW, tasks)
    return claimed


def test_a_connection_has_one_evaluation_under_way_and_another_after_it_ends(
    db: Session, version: TaskSetVersion
) -> None:
    """A second is refused while the first is queued or running, and allowed once it has ended."""
    first = started(db, version)
    assert (first.status, first.stage, first.solvers) == ("queued", "checking", SOLVERS)
    with pytest.raises(AlreadyEvaluating):
        started(db, version)
    claimed = evaluations.claim(db, first.id, NOW, PATIENCE)
    assert claimed is not None
    with pytest.raises(AlreadyEvaluating):
        started(db, version)
    assert evaluations.finish(db, claimed, later(5), "finished")
    assert started(db, version, later(6)).status == "queued"


@pytest.mark.parametrize(
    ("solvers", "said"),
    [
        ([], "at least one solver"),
        ([{"show": "grounded", "provider": "p", "model": f"m{n}"} for n in range(7)], "at most 6 solvers"),
        ([SOLVERS[0], dict(SOLVERS[0])], "named twice"),
        ([{"show": "grounded", "provider": "p"}], "Each solver names"),
        ([{"show": "grounded", "provider": "p", "model": ""}], "Each solver names"),
        ([{"show": "grounded", "provider": "p", "model": "m", "key": "k"}], "Each solver names"),
    ],
)
def test_solvers_that_are_not_an_evaluations_are_refused(
    db: Session, version: TaskSetVersion, solvers: list[dict], said: str
) -> None:
    """None, more than six, one named twice, or one that does not name all three things and nothing else."""
    with pytest.raises(EvaluationError, match=said):
        evaluations.start(db, version.connection_id, version.id, version.id, solvers, None, NOW)  # type: ignore[attr-defined]
    assert db.query(Evaluation).count() == 0


def test_an_evaluation_is_claimed_once_and_its_tasks_are_stored_once(db: Session, version: TaskSetVersion) -> None:
    """Of two runners one gets it; its tasks are stored when the packages are checked, and not again."""
    evaluation = started(db, version)
    claimed = evaluations.claim(db, evaluation.id, NOW, PATIENCE)
    assert claimed is not None and claimed.status == "running"
    assert evaluations.claim(db, evaluation.id, later(1), PATIENCE) is None
    assert evaluations.store_tasks(db, claimed, later(2), 3)
    assert not evaluations.store_tasks(db, claimed, later(3), 3)
    assert [(t.place, t.status) for t in evaluations.tasks(db, claimed.id)] == [
        (1, "pending"),
        (2, "pending"),
        (3, "pending"),
    ]
    db.refresh(claimed)
    assert claimed.stage == "working"


def test_a_task_and_an_attempt_are_each_decided_once(db: Session, version: TaskSetVersion) -> None:
    """A second writing of either changes nothing and says so."""
    evaluation = working(db, version)
    assert evaluations.decide_task(db, evaluation, 1, later(1), True)
    assert not evaluations.decide_task(db, evaluation, 1, later(2), False, "Its data has changed.")
    assert evaluations.record_attempt(db, evaluation, 1, 0, later(3), **FOUND)
    assert not evaluations.record_attempt(db, evaluation, 1, 0, later(4), **(FOUND | {"solved": False}))
    (attempt,) = evaluations.attempts(db, evaluation.id)
    assert (attempt.place, attempt.solver, attempt.solved, attempt.sql, attempt.shown, attempt.model) == (
        1,
        0,
        True,
        "SELECT 1",
        ["orders"],
        "small",
    )
    (first, *_) = evaluations.tasks(db, evaluation.id)
    assert (first.status, first.reason) == ("judged", "")


def test_no_attempt_is_kept_for_a_task_that_was_not_judged_or_a_solver_that_was_not_named(
    db: Session, version: TaskSetVersion
) -> None:
    """A task not judged is not attempted; neither is one still pending, nor a solver beyond the list."""
    evaluation = working(db, version)
    assert evaluations.decide_task(db, evaluation, 1, later(1), False, "Its data has changed.")
    assert evaluations.decide_task(db, evaluation, 2, later(1), True)
    assert not evaluations.record_attempt(db, evaluation, 1, 0, later(2), **FOUND)
    assert not evaluations.record_attempt(db, evaluation, 3, 0, later(2), **FOUND)
    assert not evaluations.record_attempt(db, evaluation, 2, 2, later(2), **FOUND)
    assert evaluations.attempts(db, evaluation.id) == []
    assert evaluations.tasks(db, evaluation.id)[0].reason == "Its data has changed."


def test_the_figures_are_over_the_tasks_judged_and_say_how_many_were_not(db: Session, version: TaskSetVersion) -> None:
    """Three tasks: one not judged, two judged; one solver solves both, the other one. A solver with no
    attempt has zeros."""
    evaluation = working(db, version)
    evaluations.decide_task(db, evaluation, 1, NOW, False, "Its data has changed.")
    evaluations.decide_task(db, evaluation, 2, NOW, True)
    evaluations.decide_task(db, evaluation, 3, NOW, True)
    assert evaluations.figures(db, [evaluation])[evaluation.id] == [Figures(0, 0), Figures(0, 0)]
    for place, solver, solved in ((2, 0, True), (3, 0, True), (2, 1, True), (3, 1, False)):
        evaluations.record_attempt(db, evaluation, place, solver, NOW, **(FOUND | {"solved": solved}))
    assert evaluations.figures(db, [evaluation])[evaluation.id] == [Figures(2, 2), Figures(1, 2)]
    assert evaluations.progress(db, [evaluation.id])[evaluation.id] == Progress(3, judged=2, not_judged=1, pending=0)
    assert evaluations.figures(db, []) == {} and evaluations.progress(db, []) == {}


def test_a_silent_evaluation_reads_as_interrupted_and_is_carried_on_from_what_is_stored(
    db: Session, version: TaskSetVersion
) -> None:
    """Its place is kept; another claim takes it; the first claimant's writes no longer count; what was decided
    is still there and is not decided again."""
    first = working(db, version)
    evaluations.decide_task(db, first, 1, NOW, True)
    evaluations.record_attempt(db, first, 1, 0, NOW, **FOUND)
    db.commit()
    assert evaluations.as_read(first, later(60), PATIENCE) == "running"
    assert evaluations.as_read(first, later(121), PATIENCE) == "interrupted"
    assert evaluations.to_carry_on(db, later(121), PATIENCE) == [first.id]
    with pytest.raises(AlreadyEvaluating):
        started(db, version, later(121))

    old_claim = first.claimed_at
    second = evaluations.claim(db, first.id, later(121), PATIENCE)
    assert second is not None
    stale = Evaluation(id=first.id, claimed_at=old_claim, solvers=SOLVERS)
    assert evaluations.heard(db, stale, later(122)) is None
    assert not evaluations.decide_task(db, stale, 2, later(122), True)
    assert not evaluations.record_attempt(db, stale, 1, 1, later(122), **FOUND)
    assert not evaluations.finish(db, stale, later(122), "finished")

    assert not evaluations.store_tasks(db, second, later(123), 3)
    assert not evaluations.record_attempt(db, second, 1, 0, later(123), **(FOUND | {"solved": False}))
    assert evaluations.record_attempt(db, second, 1, 1, later(123), **FOUND)
    assert [(a.solver, a.solved) for a in evaluations.attempts(db, first.id)] == [(0, True), (1, True)]


def test_cancelling_stops_a_queued_one_at_once_and_a_running_one_when_it_next_asks(
    db: Session, version: TaskSetVersion
) -> None:
    """What was decided before stays, and a cancelled evaluation is not taken up again."""
    queued = started(db, version)
    evaluations.cancel(db, queued, later(1), PATIENCE)
    assert (queued.status, queued.stopped) == ("cancelled", "Cancelled.")
    assert evaluations.claim(db, queued.id, later(2), PATIENCE) is None

    running = working(db, version)
    evaluations.decide_task(db, running, 1, NOW, True)
    evaluations.record_attempt(db, running, 1, 0, NOW, **FOUND)
    evaluations.cancel(db, running, later(1), PATIENCE)
    assert running.status == "running"
    assert evaluations.heard(db, running, later(2)) is True
    assert evaluations.finish(db, running, later(3), "cancelled", "Cancelled.")
    assert len(evaluations.attempts(db, running.id)) == 1
    assert evaluations.to_carry_on(db, later(500), PATIENCE) == []


def test_evaluations_are_listed_newest_first_and_by_version_and_go_with_their_connection(
    db: Session, version: TaskSetVersion
) -> None:
    """Deleting the connection takes its evaluations, their tasks and their attempts."""
    connection_id = version.connection_id  # type: ignore[attr-defined]
    first = working(db, version)
    evaluations.decide_task(db, first, 1, NOW, True)
    evaluations.record_attempt(db, first, 1, 0, NOW, **FOUND)
    evaluations.finish(db, first, later(1), "finished")
    second = started(db, version, later(2))
    db.commit()
    assert [e.id for e in evaluations.of_connections(db, [connection_id], 10)] == [second.id, first.id]
    assert [e.id for e in evaluations.of_connections(db, [connection_id], 10, version.id)] == [second.id, first.id]
    assert evaluations.of_connections(db, [connection_id], 10, first.id) == []
    assert evaluations.of_connections(db, [], 10) == []

    db.delete(db.get(Connection, connection_id))
    db.commit()
    assert db.query(Evaluation).count() == 0
    assert evaluations.tasks(db, first.id) == [] and evaluations.attempts(db, first.id) == []
