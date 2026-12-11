"""Task sets: named working lists of approved tasks of one connection."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from graph_task_factory.dal import runs, task_sets, tasks
from graph_task_factory.dal.models import (
    Connection,
    Task,
    TaskSet,
    TaskSetItem,
    TaskSetVersion,
    TaskSetVersionItem,
    User,
    Workspace,
)
from graph_task_factory.dal.task_sets import SetError

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


def a_connection(db: Session, name: str) -> Connection:
    workspace = Workspace(name="Analytics", created_at=NOW)
    db.add(workspace)
    db.flush()
    made = Connection(
        workspace_id=workspace.id,
        name=name,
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
def connection(db: Session) -> Connection:
    return a_connection(db, "Warehouse")


def accepted(db: Session, connection: Connection, n: int, approve: bool = True) -> list[Task]:
    """`n` accepted tasks of the connection, a second apart, approved unless said otherwise."""
    run = runs.start(db, connection.id, connection.id, {"count": n}, 7, None, NOW)
    mine = runs.claim(db, run.id, NOW, runs.RunPatience())
    proposals = [{"proposal": {}, "title": f"T{i}", "shape": "filter", "difficulty": "easy"} for i in range(n)]
    runs.store_proposals(db, mine, NOW, proposals, {})
    made = []
    for i, row in enumerate(runs.pending_tasks(db, run.id)):
        found = {"question": "Q?", "package": f"packages/c/{run.id}/{row.id}"}
        assert tasks.record_accepted(db, mine, row.id, later(i), found, tables=["t"], result_hash="h", snapshot="s")
        task = tasks.by_run_task(db, [row.id])[row.id].task
        if approve:
            tasks.review(db, task, 1, "approved", "", "", None, later(i))
        made.append(task)
    runs.finish(db, mine, later(n), "finished")
    db.commit()
    return made


def test_a_set_is_made_for_a_connection_with_a_name_of_its_own_whatever_the_case(
    db: Session, connection: Connection
) -> None:
    """Spaces are tidied. The same name is refused for the same connection, and taken freely by another."""
    made = task_sets.create(db, connection.id, "  June   baseline ", " What we measure on. ", None, NOW)
    assert (made.name, made.note, made.created_at, made.changed_at) == (
        "June baseline",
        "What we measure on.",
        NOW,
        NOW,
    )
    with pytest.raises(SetError, match="already has a task set called 'june BASELINE'"):
        task_sets.create(db, connection.id, "june BASELINE", "", None, NOW)
    other = a_connection(db, "Ledger")
    assert task_sets.create(db, other.id, "June baseline", "", None, NOW).connection_id == other.id
    for name, says in (("   ", "needs a name"), ("x" * 121, "at most 120 characters")):
        with pytest.raises(SetError, match=says):
            task_sets.create(db, connection.id, name, "", None, NOW)
    with pytest.raises(SetError, match="at most 2,000 characters"):
        task_sets.create(db, connection.id, "Another", "x" * 2001, None, NOW)


def test_a_set_is_renamed_unless_the_name_is_another_sets(db: Session, connection: Connection) -> None:
    first = task_sets.create(db, connection.id, "First", "", None, NOW)
    task_sets.create(db, connection.id, "Second", "", None, NOW)
    assert task_sets.change(db, first, "First", "", later(1)) is False and first.changed_at == NOW
    assert task_sets.change(db, first, "FIRST", "Why.", later(2)) is True, "its own name in another case is its own"
    assert (first.name, first.note, first.changed_at) == ("FIRST", "Why.", later(2))
    with pytest.raises(SetError, match="already has a task set called 'second'"):
        task_sets.change(db, first, "second", "", later(3))


def test_only_approved_tasks_of_the_sets_connection_are_added_and_all_or_none(
    db: Session, connection: Connection
) -> None:
    """One waiting task, or one task of another connection, among those asked for: nothing is added, and the
    refusal says how many and why."""
    approved = accepted(db, connection, 3)
    (waiting,) = accepted(db, connection, 1, approve=False)
    (rejected,) = accepted(db, connection, 1, approve=False)
    tasks.review(db, rejected, 1, "rejected", "trivial", "", None, later(50))
    (theirs,) = accepted(db, a_connection(db, "Ledger"), 1)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)

    for wrong, says in [
        ([approved[0].id, waiting.id], "1 task is not approved"),
        ([waiting.id, rejected.id], "2 tasks are not approved"),
        ([approved[0].id, theirs.id], "1 task is not of this set's connection"),
    ]:
        with pytest.raises(SetError, match=says):
            task_sets.add(db, found, wrong, None, later(60))
    assert task_sets.size(db, found.id) == 0

    assert task_sets.add(db, found, [approved[0].id, approved[1].id, approved[0].id], None, later(61)) == 2
    assert task_sets.add(db, found, [approved[1].id, approved[2].id], None, later(62)) == 1, "one was there already"
    assert task_sets.add(db, found, [approved[2].id], None, later(63)) == 0
    assert [e.task.title for e in task_sets.items(db, found.id)] == ["T0", "T1", "T2"]
    # In the order asked for, not the order the tasks were made in.
    again = task_sets.create(db, connection.id, "Another order", "", None, NOW)
    task_sets.add(db, again, [approved[2].id, approved[0].id], None, later(70))
    task_sets.add(db, again, [approved[1].id], None, later(70))
    assert [e.task.title for e in task_sets.items(db, again.id)] == ["T2", "T0", "T1"]
    assert found.changed_at == later(62)


def test_a_task_rejected_after_it_was_added_stays_in_the_list_and_says_so(db: Session, connection: Connection) -> None:
    """Review goes on after a task is in a set. The list keeps it, with how it now stands."""
    one, two = accepted(db, connection, 2)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [one.id, two.id], None, later(60))
    tasks.review(db, two, 1, "rejected", "sql_wrong", "", None, later(70))
    assert [(e.task.title, e.standing) for e in task_sets.items(db, found.id)] == [
        ("T0", "approved"),
        ("T1", "rejected"),
    ]


def test_a_task_is_taken_out_and_a_set_holds_no_more_than_it_may(
    db: Session, connection: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    one, two, three = accepted(db, connection, 3)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    monkeypatch.setattr(task_sets, "MAX_TASKS", 2)
    with pytest.raises(SetError, match="holds at most 2 tasks"):
        task_sets.add(db, found, [one.id, two.id, three.id], None, later(60))
    assert task_sets.add(db, found, [one.id, two.id], None, later(61)) == 2
    with pytest.raises(SetError, match="holds at most 2 tasks"):
        task_sets.add(db, found, [three.id], None, later(62))
    assert task_sets.take_out(db, found, one.id, later(63)) is True and found.changed_at == later(63)
    assert task_sets.take_out(db, found, one.id, later(64)) is False
    assert task_sets.add(db, found, [three.id], None, later(65)) == 1


def test_sets_are_listed_with_their_size_and_a_task_says_which_sets_hold_it(
    db: Session, connection: Connection
) -> None:
    one, two = accepted(db, connection, 2)
    first = task_sets.create(db, connection.id, "A first", "", None, NOW)
    second = task_sets.create(db, connection.id, "B second", "", None, later(1))
    task_sets.add(db, first, [one.id, two.id], None, later(10))
    task_sets.add(db, second, [one.id], None, later(5))
    listed = task_sets.of_connections(db, [connection.id])
    assert [(s.name, n) for s, n in listed] == [("A first", 2), ("B second", 1)], "the most recently changed first"
    assert task_sets.of_connections(db, []) == []
    held = task_sets.holding(db, [one.id, two.id])
    assert [s.name for s in held[one.id]] == ["A first", "B second"] and [s.name for s in held[two.id]] == ["A first"]


def test_a_set_goes_without_its_tasks_and_with_its_connection(db: Session, connection: Connection) -> None:
    """Deleting a set leaves its tasks. Deleting a task takes it out of every set. The connection takes all."""
    one, two = accepted(db, connection, 2)
    kept = task_sets.create(db, connection.id, "Kept", "", None, NOW)
    gone = task_sets.create(db, connection.id, "Gone", "", None, NOW)
    task_sets.add(db, kept, [one.id, two.id], None, later(1))
    task_sets.add(db, gone, [one.id], None, later(1))
    task_sets.remove(db, gone)
    assert db.scalar(select(func.count()).select_from(Task)) == 2 and task_sets.size(db, kept.id) == 2
    db.delete(two)
    db.flush()
    assert task_sets.size(db, kept.id) == 1
    db.delete(connection)
    db.flush()
    for kind in (TaskSet, TaskSetItem):
        assert db.scalar(select(func.count()).select_from(kind)) == 0


def facts(held: list[Task], **states: str) -> list[task_sets.Frozen]:
    return [
        task_sets.Frozen(t.id, f"hash-of-{t.title}", f"content-of-{t.title}", states.get(t.title, "unchanged"))
        for t in held
    ]


def test_freezing_numbers_versions_and_takes_each_tasks_current_revision_in_the_sets_order(
    db: Session, connection: Connection
) -> None:
    """Version 1 of two tasks, then a third is added and version 2 has three. Version 1 is as it was."""
    one, two, three = accepted(db, connection, 3)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [two.id, one.id], None, later(10))
    first = task_sets.freeze(db, found, " The first cut. ", facts([one, two], T1="changed"), None, later(20))
    assert (first.number, first.set_name, first.note, first.task_count, first.frozen_at) == (
        1,
        "Baseline",
        "The first cut.",
        2,
        later(20),
    )
    held = task_sets.version_items(db, first.id)
    assert [(i.place, i.title, i.revision_number, i.result_hash, i.data_state) for i in held] == [
        (1, "T1", 1, "hash-of-T1", "changed"),
        (2, "T0", 1, "hash-of-T0", "unchanged"),
    ]
    assert [i.content_hash for i in held] == ["content-of-T1", "content-of-T0"]
    assert first.fingerprint == task_sets.fingerprint([(two.id, 1, "content-of-T1"), (one.id, 1, "content-of-T0")])

    task_sets.add(db, found, [three.id], None, later(30))
    task_sets.change(db, found, "Renamed since", "", later(31))
    second = task_sets.freeze(db, found, "", facts([one, two, three]), None, later(40))
    assert (second.number, second.task_count, second.set_name) == (2, 3, "Renamed since")
    assert second.fingerprint != first.fingerprint
    assert [v.number for v in task_sets.versions(db, [found.id])[found.id]] == [2, 1]
    assert task_sets.version(db, found.id, 1).set_name == "Baseline" and task_sets.version(db, found.id, 9) is None
    assert [i.title for i in task_sets.version_items(db, first.id)] == ["T1", "T0"]


def test_a_fingerprint_is_the_same_for_the_same_tasks_and_differs_with_any_of_them() -> None:
    """The same tasks, revisions and results in the same order; and each of the four ways of differing."""
    a, b = uuid.UUID(int=1), uuid.UUID(int=2)
    same = task_sets.fingerprint([(a, 1, "x"), (b, 1, "y")])
    assert same == task_sets.fingerprint([(a, 1, "x"), (b, 1, "y")]) and len(same) == 64
    for other in ([(b, 1, "y"), (a, 1, "x")], [(a, 2, "x"), (b, 1, "y")], [(a, 1, "z"), (b, 1, "y")], [(a, 1, "x")]):
        assert task_sets.fingerprint(other) != same


def test_freezing_is_refused_for_an_empty_set_a_task_not_approved_and_a_package_not_checked(
    db: Session, connection: Connection
) -> None:
    """Each says why, and no version is made."""
    one, two = accepted(db, connection, 2)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    with pytest.raises(SetError, match="The set is empty"):
        task_sets.freeze(db, found, "", [], None, later(1))
    task_sets.add(db, found, [one.id, two.id], None, later(2))
    with pytest.raises(SetError, match="The package of 1 task was not checked"):
        task_sets.freeze(db, found, "", facts([one]), None, later(3))
    tasks.review(db, two, 1, "rejected", "trivial", "", None, later(4))
    assert [e.task.title for e in task_sets.not_approved(db, found.id)] == ["T1"]
    with pytest.raises(SetError, match="1 task is not approved"):
        task_sets.freeze(db, found, "", facts([one, two]), None, later(5))
    with pytest.raises(SetError, match="at most 2,000 characters"):
        task_sets.freeze(db, found, "x" * 2001, facts([one, two]), None, later(6))
    assert task_sets.versions(db, [found.id]) == {}


def test_a_version_is_as_it_was_whatever_happens_to_its_set_and_its_tasks_afterwards(
    db: Session, connection: Connection
) -> None:
    """A task is rejected in review, another is taken out, the set is renamed and frozen again: version 1 still
    lists the two tasks it was frozen with."""
    one, two = accepted(db, connection, 2)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [one.id, two.id], None, later(1))
    first = task_sets.freeze(db, found, "", facts([one, two]), None, later(2))
    before = [(i.task_id, i.revision_number, i.result_hash, i.title) for i in task_sets.version_items(db, first.id)]
    tasks.review(db, two, 1, "rejected", "sql_wrong", "", None, later(3))
    task_sets.take_out(db, found, two.id, later(4))
    task_sets.change(db, found, "Another name", "", later(5))
    task_sets.freeze(db, found, "", facts([one]), None, later(6))
    db.expire_all()
    again = task_sets.version(db, found.id, 1)
    assert (again.fingerprint, again.task_count, again.set_name) == (first.fingerprint, 2, "Baseline")
    assert [
        (i.task_id, i.revision_number, i.result_hash, i.title) for i in task_sets.version_items(db, again.id)
    ] == before


def test_the_database_refuses_to_change_a_version_or_one_of_its_tasks(db: Session, connection: Connection) -> None:
    """Not the note, not the fingerprint, not a task's result hash: a version is written once. It still goes
    with its connection, and the person who froze it can be deleted."""
    (one,) = accepted(db, connection, 1)
    someone = User(email="ada@example.com", name="Ada", password_hash="x", created_at=NOW)
    db.add(someone)
    db.flush()
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [one.id], None, later(1))
    version = task_sets.freeze(db, found, "As frozen.", facts([one]), someone.id, later(2))
    db.commit()
    for change in (
        "UPDATE task_set_versions SET note = 'changed'",
        "UPDATE task_set_versions SET fingerprint = 'changed'",
        "UPDATE task_set_version_items SET result_hash = 'changed'",
        "UPDATE task_set_version_items SET title = 'changed'",
    ):
        with pytest.raises(DBAPIError, match="a frozen version cannot be changed"), db.begin_nested():
            db.execute(text(change))
    db.delete(someone)
    db.flush()
    db.expire_all()
    kept = task_sets.version(db, found.id, 1)
    assert (kept.frozen_by, kept.note, kept.fingerprint) == (None, "As frozen.", version.fingerprint)
    db.delete(connection)
    db.flush()
    for kind in (TaskSetVersion, TaskSetVersionItem, TaskSet):
        assert db.scalar(select(func.count()).select_from(kind)) == 0


def test_a_set_with_a_version_is_not_deleted(db: Session, connection: Connection) -> None:
    """It can be renamed and emptied. One never frozen is deleted as before."""
    (one,) = accepted(db, connection, 1)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [one.id], None, later(1))
    task_sets.freeze(db, found, "", facts([one]), None, later(2))
    with pytest.raises(SetError, match="This set has a version, which is kept"):
        task_sets.remove(db, found)
    assert task_sets.take_out(db, found, one.id, later(3)) and task_sets.change(db, found, "Renamed", "", later(4))
    assert task_sets.version(db, found.id, 1).task_count == 1
