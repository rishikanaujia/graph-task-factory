"""Accepted tasks: made with their run's row, listed by how they stand, and reviewed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal import runs, tasks
from graph_task_factory.dal.models import Connection, Run, RunTask, Task, TaskReview, TaskRevision, User, Workspace
from graph_task_factory.dal.tasks import InvalidReview

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PATIENCE = runs.RunPatience()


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


@pytest.fixture
def reviewer(db: Session) -> User:
    user = User(email="ada@example.com", name="Ada", password_hash="x", created_at=NOW)
    db.add(user)
    db.commit()
    return user


def working(db: Session, connection: Connection, n: int = 3) -> tuple[Run, list[RunTask]]:
    """A claimed run with `n` proposals stored, each of another shape."""
    run = runs.start(db, connection.id, connection.id, {"count": n}, 7, None, NOW)
    mine = runs.claim(db, run.id, NOW, PATIENCE)
    shapes = ["filter", "join", "aggregate", "ranking"]
    proposals = [
        {"proposal": {}, "title": f"T{i}", "shape": shapes[i % 4], "difficulty": "easy" if i % 2 == 0 else "hard"}
        for i in range(n)
    ]
    runs.store_proposals(db, mine, NOW, proposals, {})
    return mine, runs.pending_tasks(db, run.id)


def accept(db: Session, run: Run, row: RunTask, at: datetime = NOW) -> Task:
    found = {"question": f"Q {row.title}?", "package": f"packages/c/{run.id}/{row.id}"}
    assert tasks.record_accepted(db, run, row.id, at, found, tables=["orders"], result_hash="abc", snapshot="s-1")
    return db.scalars(select(Task).where(Task.run_task_id == row.id)).one()


def test_an_accepted_row_and_its_task_are_made_together_or_not_at_all(db: Session, connection: Connection) -> None:
    """Accepting writes the row, the task and its first revision. A row already decided makes no second task."""
    run, (first, second, _) = working(db, connection)
    task = accept(db, run, first)
    db.refresh(first)
    assert (first.status, first.package) == ("accepted", f"packages/c/{run.id}/{first.id}")
    assert (task.title, task.shape, task.difficulty, task.tables, task.current_revision) == (
        "T0",
        "filter",
        "easy",
        ["orders"],
        1,
    )
    (revision,) = db.scalars(select(TaskRevision).where(TaskRevision.task_id == task.id)).all()
    assert (revision.number, revision.package, revision.result_hash, revision.snapshot) == (
        1,
        first.package,
        "abc",
        "s-1",
    )

    again = {"question": "Another?", "package": "packages/elsewhere"}
    assert not tasks.record_accepted(db, run, first.id, later(1), again, tables=[], result_hash=None, snapshot="")
    assert db.scalar(select(func.count()).select_from(Task)) == 1
    # A run that is no longer this claimant's accepts nothing.
    runs.finish(db, run, later(2), "cancelled")
    assert not tasks.record_accepted(db, run, second.id, later(3), again, tables=[], result_hash=None, snapshot="")
    db.refresh(second)
    assert second.status == "pending" and db.scalar(select(func.count()).select_from(Task)) == 1


def test_a_task_waits_until_reviewed_and_its_latest_review_is_its_standing(
    db: Session, connection: Connection, reviewer: User
) -> None:
    """Waiting, then rejected with a reason, then approved: each review is kept, and the last one counts."""
    run, rows = working(db, connection, 1)
    task = accept(db, run, rows[0])
    assert tasks.one(db, task.id).standing == "waiting"

    first = tasks.review(
        db, task, 1, "rejected", "question_unclear", " It can mean two things. ", reviewer.id, later(1)
    )
    assert (first.number, first.reason, first.note) == (1, "question_unclear", "It can mean two things.")
    listed = tasks.one(db, task.id)
    assert (listed.standing, listed.review.id) == ("rejected", first.id)

    second = tasks.review(db, task, 1, "approved", "", "", reviewer.id, later(1))
    assert second.number == 2, "at the same moment as the first, and still after it"
    listed = tasks.one(db, task.id)
    assert (listed.standing, listed.review.reviewed_by) == ("approved", reviewer.id)
    assert [r.decision for r in tasks.reviews(db, listed.revision.id)] == ["approved", "rejected"]
    assert tasks.by_run_task(db, [rows[0].id])[rows[0].id].standing == "approved"


@pytest.mark.parametrize(
    ("decision", "reason", "note", "revision", "said"),
    [
        ("accepted", "", "", 1, "approves or rejects"),
        ("rejected", "", "", 1, "Say why"),
        ("rejected", "because", "", 1, "Say why"),
        ("rejected", "other", "  ", 1, "what the other reason is"),
        ("approved", "trivial", "", 1, "no reason for rejecting"),
        ("approved", "", "", 2, "it is at revision 1"),
        ("approved", "", "x" * 2001, 1, "at most 2,000 characters"),
    ],
)
def test_a_review_that_cannot_be_recorded_says_why_and_writes_nothing(
    db: Session, connection: Connection, decision: str, reason: str, note: str, revision: int, said: str
) -> None:
    run, rows = working(db, connection, 1)
    task = accept(db, run, rows[0])
    with pytest.raises(InvalidReview, match=said):
        tasks.review(db, task, revision, decision, reason, note, None, later(1))
    assert db.scalar(select(func.count()).select_from(TaskReview)) == 0


def test_every_fixed_reason_is_taken_and_the_database_refuses_another_decision(
    db: Session, connection: Connection
) -> None:
    """Each reason rejects; "other" with its note. A decision outside the two cannot be stored at all."""
    run, rows = working(db, connection, 1)
    task = accept(db, run, rows[0])
    for n, reason in enumerate(tasks.REJECTION_REASONS, 1):
        made = tasks.review(db, task, 1, "rejected", reason, "Why." if reason == "other" else "", None, later(n))
        assert (made.number, made.reason) == (n, reason)
    revision = tasks.one(db, task.id).revision
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(TaskReview(revision_id=revision.id, number=99, decision="maybe", reviewed_at=NOW))
        db.flush()


def test_tasks_are_listed_newest_first_by_standing_shape_and_difficulty_with_counts(
    db: Session, connection: Connection
) -> None:
    """Four tasks: one approved, one rejected, two waiting. Each filter narrows, and the total is the filter's."""
    run, rows = working(db, connection, 4)
    made = [accept(db, run, row, later(n)) for n, row in enumerate(rows)]
    tasks.review(db, made[0], 1, "approved", "", "", None, later(10))
    tasks.review(db, made[1], 1, "rejected", "trivial", "", None, later(11))
    ids = [connection.id]

    everything, total = tasks.listed(db, ids)
    assert [e.task.title for e in everything] == ["T3", "T2", "T1", "T0"] and total == 4
    assert [e.standing for e in everything] == ["waiting", "waiting", "rejected", "approved"]
    assert tasks.counts(db, ids) == {"waiting": 2, "approved": 1, "rejected": 1}

    waiting, total = tasks.listed(db, ids, standing="waiting")
    assert [e.task.title for e in waiting] == ["T3", "T2"] and total == 2
    assert [e.task.title for e in tasks.listed(db, ids, standing="approved")[0]] == ["T0"]
    assert [e.task.title for e in tasks.listed(db, ids, standing="rejected")[0]] == ["T1"]
    assert [e.task.title for e in tasks.listed(db, ids, shape="join")[0]] == ["T1"]
    assert [e.task.title for e in tasks.listed(db, ids, difficulty="hard")[0]] == ["T3", "T1"]
    page, total = tasks.listed(db, ids, limit=2, offset=1)
    assert [e.task.title for e in page] == ["T2", "T1"] and total == 4
    assert tasks.listed(db, []) == ([], 0) and tasks.counts(db, []) == {"waiting": 0, "approved": 0, "rejected": 0}


def test_a_connections_tasks_and_their_reviews_go_with_it(db: Session, connection: Connection, reviewer: User) -> None:
    """Deleting the connection deletes its tasks, revisions and reviews. Deleting a reviewer keeps the review."""
    run, rows = working(db, connection, 1)
    task = accept(db, run, rows[0])
    made = tasks.review(db, task, 1, "approved", "", "", reviewer.id, later(1))
    db.delete(reviewer)
    db.flush()
    db.refresh(made)
    assert made.reviewed_by is None and made.decision == "approved"
    db.delete(connection)
    db.flush()
    for kind in (Task, TaskRevision, TaskReview):
        assert db.scalar(select(func.count()).select_from(kind)) == 0
