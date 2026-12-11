"""A run's life: started once, claimed once, stored as it goes, and carried on after it goes silent."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal import runs
from graph_task_factory.dal.models import Connection, Run, RunTask, Workspace
from graph_task_factory.dal.runs import AlreadyRunning, RunPatience

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PATIENCE = RunPatience()
ASKED = {"count": 2, "shapes": ["filter", "join"], "max_joins": 2, "repairs": 2}


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def connection(db: Session) -> Connection:
    workspace = Workspace(name="Analytics", created_at=NOW)
    db.add(workspace)
    db.flush()
    made = Connection(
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
    db.add(made)
    db.commit()
    return made


def started(db: Session, connection: Connection, at: datetime = NOW) -> Run:
    return runs.start(db, connection.id, connection.id, dict(ASKED), 7, None, at)


def proposals(n: int) -> list[dict]:
    return [
        {"proposal": {"title": f"T{i}"}, "title": f"T{i}", "shape": "filter", "difficulty": "easy"} for i in range(n)
    ]


def test_a_connection_has_one_run_under_way_and_another_after_it_ends(db: Session, connection: Connection) -> None:
    """A second run is refused while the first is queued or running, and allowed once it has ended."""
    run = started(db, connection)
    assert (run.status, run.stage, run.seed, run.asked) == ("queued", "proposing", 7, ASKED)
    with pytest.raises(AlreadyRunning):
        started(db, connection)
    claimed = runs.claim(db, run.id, later(1), PATIENCE)
    with pytest.raises(AlreadyRunning):
        started(db, connection)
    assert runs.finish(db, claimed, later(2), "finished")
    assert started(db, connection, later(3)).status == "queued"


def test_a_run_is_claimed_once_while_it_is_heard_from(db: Session, connection: Connection) -> None:
    """Of two claims one gets it; a run that is at work is not taken by another."""
    run = started(db, connection)
    mine = runs.claim(db, run.id, later(1), PATIENCE)
    assert mine is not None and mine.status == "running"
    assert runs.claim(db, run.id, later(2), PATIENCE) is None
    assert runs.heard(db, mine, later(100)) is False
    assert runs.claim(db, run.id, later(200), PATIENCE) is None, "heard from 100 seconds ago: still believed"
    assert runs.as_read(mine, later(200), PATIENCE) == "running"


def test_a_silent_run_reads_as_interrupted_keeps_its_place_and_is_carried_on(
    db: Session, connection: Connection
) -> None:
    """Silent for more than two minutes: interrupted. It still holds the connection's place; claiming it again
    carries it on, and nothing its first claimant writes afterwards counts."""
    run = started(db, connection)
    first = runs.claim(db, run.id, later(1), PATIENCE)
    assert runs.store_proposals(db, first, later(2), proposals(2), {"proposed": 2})
    db.refresh(run)
    assert runs.as_read(run, later(2 + 121), PATIENCE) == runs.INTERRUPTED and run.status == "running"
    with pytest.raises(AlreadyRunning):
        started(db, connection, later(300))
    assert runs.to_carry_on(db, later(300), PATIENCE) == [run.id]

    # As it is in a job of its own: the first claimant holds the run as it claimed it.
    db.expunge(first)
    second = runs.claim(db, run.id, later(300), PATIENCE)
    assert second is not None and second.stage == "working"
    assert runs.to_carry_on(db, later(301), PATIENCE) == []
    task = runs.pending_tasks(db, run.id)[0]
    # The first claimant was only slow. Its marks, its tasks and its ending are all refused.
    assert runs.heard(db, first, later(302)) is None
    assert not runs.decide_task(db, first, task.id, later(302), "accepted")
    assert not runs.finish(db, first, later(302), "finished")
    assert runs.decide_task(db, second, task.id, later(303), "accepted", question="Q?")
    assert runs.finish(db, second, later(304), "finished")


def test_proposals_are_stored_once_and_a_task_is_decided_once(db: Session, connection: Connection) -> None:
    """Storing proposals moves the run to working and cannot be done twice; a decided task is not decided again."""
    run = started(db, connection)
    mine = runs.claim(db, run.id, later(1), PATIENCE)
    assert runs.store_proposals(db, mine, later(2), proposals(3), {"proposed": 3, "duplicates": 1})
    assert not runs.store_proposals(db, mine, later(3), proposals(5), {"proposed": 5})
    db.refresh(run)
    assert (run.stage, run.found) == ("working", {"proposed": 3, "duplicates": 1})
    waiting = runs.pending_tasks(db, run.id)
    assert [(t.place, t.title, t.status) for t in waiting] == [
        (1, "T0", "pending"),
        (2, "T1", "pending"),
        (3, "T2", "pending"),
    ]

    first = waiting[0]
    assert runs.decide_task(db, mine, first.id, later(4), "rejected by the checks", failed_check="runs", reason="No.")
    assert not runs.decide_task(db, mine, first.id, later(5), "accepted")
    db.refresh(first)
    assert (first.status, first.failed_check, first.reason, first.decided_at) == (
        "rejected by the checks",
        "runs",
        "No.",
        later(4),
    )
    assert [t.place for t in runs.pending_tasks(db, run.id)] == [2, 3]
    assert [t.place for t in runs.tasks(db, run.id)] == [1, 2, 3]


def test_cancelling_ends_a_queued_or_interrupted_run_at_once_and_asks_a_running_one(
    db: Session, connection: Connection
) -> None:
    """No runner is there to tell a queued or silent run, so it is cancelled here; a running one is asked."""
    run = started(db, connection)
    runs.cancel(db, run, later(1), PATIENCE)
    assert (run.status, run.stopped) == ("cancelled", "Cancelled.")
    assert runs.claim(db, run.id, later(2), PATIENCE) is None

    run = started(db, connection, later(10))
    mine = runs.claim(db, run.id, later(11), PATIENCE)
    runs.cancel(db, run, later(12), PATIENCE)
    assert run.status == "running" and run.cancel_requested
    assert runs.heard(db, mine, later(13)) is True
    assert runs.finish(db, mine, later(14), "cancelled", "Cancelled.")

    run = started(db, connection, later(20))
    runs.claim(db, run.id, later(21), PATIENCE)
    runs.cancel(db, run, later(21 + 500), PATIENCE)
    assert run.status == "cancelled", "interrupted: cancelled at once"


def test_a_run_whose_cancelling_was_asked_for_is_not_carried_on(db: Session, connection: Connection) -> None:
    """Asked to stop and then silent: nothing takes it up again."""
    run = started(db, connection)
    runs.claim(db, run.id, later(1), PATIENCE)
    runs.cancel(db, run, later(2), PATIENCE)
    assert runs.to_carry_on(db, later(600), PATIENCE) == []
    assert runs.claim(db, run.id, later(600), PATIENCE) is None


def test_a_run_never_handed_over_is_marked_failed_and_the_latest_run_is_found(
    db: Session, connection: Connection
) -> None:
    run = started(db, connection)
    runs.fail_unstarted(db, run, later(1), "The queue did not take it.")
    db.refresh(run)
    assert (run.status, run.stopped) == ("failed", "The queue did not take it.")
    newer = started(db, connection, later(5))
    assert runs.latest(db, [connection.id]) == {connection.id: newer} and runs.latest(db, []) == {}
    assert runs.unfinished(newer) and not runs.unfinished(run)


def test_a_runs_tasks_go_with_it_and_a_status_outside_the_list_is_refused(db: Session, connection: Connection) -> None:
    """Deleting the connection deletes its runs and their tasks; the database refuses an unknown task status."""
    run = started(db, connection)
    mine = runs.claim(db, run.id, later(1), PATIENCE)
    runs.store_proposals(db, mine, later(2), proposals(1), {})
    task = runs.pending_tasks(db, run.id)[0]
    with pytest.raises(IntegrityError), db.begin_nested():
        runs.decide_task(db, mine, task.id, later(3), "rejected")
    run_id, task_id = run.id, task.id
    db.delete(connection)
    db.flush()
    db.expunge_all()
    assert db.get(Run, run_id) is None and db.get(RunTask, task_id) is None


def test_the_runners_models_are_recorded_by_role_and_replaced_when_reported_again(db: Session) -> None:
    """What the API reads to say which models a run will use: names and whether they are local, nothing else."""
    assert runs.models(db) == {}
    runs.report_models(db, {"author": {"provider": "ollama", "model": "small", "local": True}}, NOW)
    runs.report_models(db, {"author": {"provider": "litellm", "model": "large", "local": False}}, later(60))
    db.expire_all()
    (author,) = runs.models(db).values()
    assert (author.role, author.provider, author.model, author.local, author.reported_at) == (
        "author",
        "litellm",
        "large",
        False,
        later(60),
    )


def test_patience_with_runs_comes_from_the_environment() -> None:
    assert RunPatience.from_env({}).silent == timedelta(seconds=120)
    assert RunPatience.from_env({runs.SILENT_ENV: "45"}).silent == timedelta(seconds=45)
    with pytest.raises(ValueError, match=runs.SILENT_ENV):
        RunPatience.from_env({runs.SILENT_ENV: "soon"})
