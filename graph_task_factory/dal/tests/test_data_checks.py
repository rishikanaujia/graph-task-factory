"""Checks of tasks' data: one of a connection at a time, each task's answer once, and what a set may freeze."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from graph_task_factory.dal import data_checks, task_edits, task_sets, tasks
from graph_task_factory.dal.data_checks import AlreadyChecking, CheckPatience, Found
from graph_task_factory.dal.models import Connection, DataCheck, Task, TaskDataCheck, TaskRevision
from graph_task_factory.dal.tests.test_task_sets import a_connection, accepted, facts

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
PATIENCE = CheckPatience()


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def connection(db: Session) -> Connection:
    return a_connection(db, "Warehouse")


def revision_of(db: Session, task: Task) -> TaskRevision:
    return tasks.one(db, task.id).revision


def running(db: Session, connection: Connection, at: datetime = NOW, **more: object) -> DataCheck:
    check = data_checks.start(db, connection.id, None, at, PATIENCE, **more)  # type: ignore[arg-type]
    return data_checks.claim(db, check.id, at)


def test_a_check_covers_the_current_revision_of_each_task_not_rejected_in_review(
    db: Session, connection: Connection
) -> None:
    """Three tasks: one approved, one waiting, one rejected. The first two are checked, the oldest first; a
    check of one task covers that task however it stands."""
    approved, waiting, rejected = accepted(db, connection, 3, approve=False)
    tasks.review(db, approved, 1, "approved", "", "", None, later(1))
    tasks.review(db, rejected, 1, "rejected", "trivial", "", None, later(1))
    check = running(db, connection)
    assert [task.id for task, _ in data_checks.to_check(db, check)] == [approved.id, waiting.id]
    assert all(revision.number == 1 for _, revision in data_checks.to_check(db, check))
    assert data_checks.taken_up(db, check, later(2), 2) and check.tasks == 2
    data_checks.finish(db, check, later(3), "finished")
    only = running(db, connection, later(4), task_id=rejected.id)
    assert [task.id for task, _ in data_checks.to_check(db, only)] == [rejected.id]


def test_each_tasks_answer_is_written_once_and_the_check_says_what_it_found(
    db: Session, connection: Connection
) -> None:
    """Answers, stale with its reason and the tables that changed, and not checked: counted as they are written.
    A second answer for the same revision in the same check is not written."""
    one, two, three = (revision_of(db, t) for t in accepted(db, connection, 3))
    check = running(db, connection)
    assert data_checks.record(db, check, one.id, later(1), "answers", changed={"orders": "its contents changed"})
    said = "Its reference SQL no longer returns the result it was validated with."
    assert data_checks.record(db, check, two.id, later(2), "stale", said, {"stores": "its row count changed"})
    assert data_checks.record(db, check, three.id, later(3), "not_checked", "It could not be checked: no answer.")
    assert not data_checks.record(db, check, one.id, later(4), "stale", "Another answer.")
    assert data_checks.found(db, [check.id])[check.id] == Found(answers=1, stale=1, not_checked=1)
    assert data_checks.found(db, [check.id])[check.id].decided == 3
    db.refresh(check)
    assert check.heard_at == later(4), "each answer says the check is alive"
    first = data_checks.standing_of(db, [one.id, two.id, three.id])
    assert (first[one.id].standing, first[one.id].changed) == (
        "answers",
        [{"table": "orders", "how": "its contents changed"}],
    )
    assert (first[two.id].standing, first[two.id].reason) == ("stale", said)
    assert three.id not in first, "nothing was learned of it: it is not checked"
    with pytest.raises(ValueError, match="not how a task's data can stand"):
        data_checks.record(db, check, one.id, later(5), "fresh")
    assert data_checks.finish(db, check, later(6), "finished") and not data_checks.finish(db, check, later(7), "failed")
    assert not data_checks.record(db, check, three.id, later(8), "answers"), "a finished check writes nothing more"


def test_a_revisions_standing_is_its_latest_check_that_learned_something(db: Session, connection: Connection) -> None:
    """Answers, then stale, then a check that could not reach the database: it is still stale. Every check is
    kept in its history."""
    (task,) = accepted(db, connection, 1)
    revision = revision_of(db, task)
    for at, standing, reason in ((1, "answers", ""), (10, "stale", "No longer."), (20, "not_checked", "No answer.")):
        check = running(db, connection, later(at))
        assert data_checks.record(db, check, revision.id, later(at + 1), standing, reason)
        data_checks.finish(db, check, later(at + 2), "finished")
    stands = data_checks.standing_of(db, [revision.id])[revision.id]
    assert (stands.standing, stands.checked_at) == ("stale", later(11))
    assert [c.standing for c in data_checks.history(db, revision.id)] == ["not_checked", "stale", "answers"]
    assert data_checks.stale_among(db, [revision.id]) == {revision.id}
    check = running(db, connection, later(30))
    data_checks.record(db, check, revision.id, later(31), "answers")
    assert data_checks.stale_among(db, [revision.id]) == set()


def test_one_check_of_a_connection_at_a_time_and_one_that_went_silent_gives_up_its_place(
    db: Session, connection: Connection
) -> None:
    """Queued or running: no second check. Silent past the time allowed: read as failed, what it found is kept,
    and the next check is taken; its own late answer is not written."""
    (task,) = accepted(db, connection, 1)
    revision = revision_of(db, task)
    waiting = data_checks.start(db, connection.id, None, NOW, PATIENCE)
    with pytest.raises(AlreadyChecking):
        data_checks.start(db, connection.id, None, later(3600), PATIENCE)
    assert data_checks.unfinished(waiting, later(3600), PATIENCE), "a queued check waits for the builder"
    mine = data_checks.claim(db, waiting.id, later(3600))
    assert mine is not None and data_checks.claim(db, waiting.id, later(3601)) is None
    assert data_checks.record(db, mine, revision.id, later(3610), "answers")
    assert data_checks.as_read(mine, later(3700), PATIENCE) == ("running", "")
    status, said = data_checks.as_read(mine, later(3731), PATIENCE)
    assert status == "failed" and "did not finish" in said and not data_checks.unfinished(mine, later(3731), PATIENCE)
    following = data_checks.start(db, connection.id, None, later(3731), PATIENCE)
    db.refresh(mine)
    assert (mine.status, following.status) == ("failed", "queued")
    assert not data_checks.record(db, mine, revision.id, later(3732), "stale", "Late.")
    assert data_checks.standing_of(db, [revision.id])[revision.id].standing == "answers"
    assert CheckPatience.from_env({"GTF_DATA_CHECK_SILENT_SECONDS": "30"}).silent == timedelta(seconds=30)
    with pytest.raises(ValueError, match="GTF_DATA_CHECK_SILENT_SECONDS"):
        CheckPatience.from_env({"GTF_DATA_CHECK_SILENT_SECONDS": "never"})


def test_a_check_says_who_asked_or_which_build_it_followed_and_is_read_through_its_connection(
    db: Session, connection: Connection
) -> None:
    """A check that followed a build names the build; a check of another connection is not found; one never
    handed to a worker is failed with why."""
    other = a_connection(db, "Ledger")
    build = connection.id
    followed = data_checks.start(db, connection.id, None, NOW, PATIENCE, origin="build", build_id=build)
    assert (followed.origin, followed.build_id, followed.task_id, followed.tasks) == ("build", build, None, None)
    assert data_checks.one(db, connection.id, followed.id).id == followed.id
    assert data_checks.one(db, other.id, followed.id) is None
    data_checks.fail_unstarted(
        db, followed, later(1), "The check could not be started: the job queue is not answering."
    )
    db.refresh(followed)
    assert (followed.status, followed.stopped.startswith("The check could not be started")) == ("failed", True)
    again = data_checks.start(db, connection.id, None, later(2), PATIENCE)
    assert [c.id for c in data_checks.of_connections(db, [connection.id, other.id])] == [again.id, followed.id]
    assert data_checks.of_connections(db, []) == []


def test_a_set_with_a_stale_task_does_not_freeze_and_one_with_a_task_never_checked_does(
    db: Session, connection: Connection
) -> None:
    """What is known to be stale refuses; what is not known does not. Checked again and answering, it freezes."""
    one, two = accepted(db, connection, 2)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [one.id, two.id], None, later(1))
    check = running(db, connection, later(2))
    data_checks.record(db, check, revision_of(db, one).id, later(3), "stale", "No longer.")
    data_checks.record(db, check, revision_of(db, two).id, later(3), "not_checked", "No answer.")
    data_checks.finish(db, check, later(4), "finished")
    assert [e.task.id for e in task_sets.stale(db, found.id)] == [one.id]
    with pytest.raises(task_sets.SetError, match="1 task is stale. Re-validate or take out what is stale"):
        task_sets.freeze(db, found, "", facts([one, two]), None, later(5))
    task_sets.take_out(db, found, one.id, later(6))
    assert task_sets.freeze(db, found, "", facts([two]), None, later(7)).number == 1, "not checked does not refuse"
    task_sets.add(db, found, [one.id], None, later(8))
    check = running(db, connection, later(9))
    data_checks.record(db, check, revision_of(db, one).id, later(10), "answers")
    assert task_sets.stale(db, found.id) == []
    assert task_sets.freeze(db, found, "", facts([one, two]), None, later(11)).number == 2


def test_a_stale_revision_does_not_make_the_revision_after_it_stale(db: Session, connection: Connection) -> None:
    """Standing is of a revision. A task whose first revision is stale and whose second has not been checked
    is not known to be stale, and its set freezes once the new revision is approved."""
    (task,) = accepted(db, connection, 1)
    first = revision_of(db, task)
    check = running(db, connection)
    data_checks.record(db, check, first.id, later(1), "stale", "No longer.")
    data_checks.finish(db, check, later(2), "finished")
    edit = task_edits.start(
        db, task, 1, "T0", "Q?", "SELECT 1", None, later(3), task_edits.EditPatience(), build_id=connection.id
    )
    mine = task_edits.claim(db, edit.id, later(3))
    made = task_edits.accept(
        db,
        mine,
        later(4),
        package=f"packages/{connection.id}/{edit.id}/{task.id}",
        result_hash="h2",
        snapshot="s2",
        shape="filter",
        difficulty="easy",
        tables=["t"],
        left_outline=False,
        checks=[],
    )
    assert made is not None and data_checks.stale_among(db, [first.id, made.id]) == {first.id}
    db.refresh(task)
    tasks.review(db, task, 2, "approved", "", "", None, later(5))
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [task.id], None, later(6))
    assert task_sets.freeze(db, found, "", facts([task]), None, later(7)).number == 1
    assert db.scalar(select(func.count()).select_from(TaskDataCheck)) == 1
