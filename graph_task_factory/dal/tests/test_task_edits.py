"""Edits of a task: one at a time, a revision only from the current one, restoring, and what stays as it was."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from graph_task_factory.dal import evaluations, task_edits, task_sets, tasks
from graph_task_factory.dal.models import Connection, Task, TaskEdit, TaskRevision, User
from graph_task_factory.dal.task_edits import AlreadyEditing, EditPatience, InvalidEdit, InvalidRestore
from graph_task_factory.dal.tests.test_task_sets import a_connection, accepted, facts

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
PATIENCE = EditPatience()
BUILD = uuid.UUID(int=7)
RUNS = [{"run": 1, "model": "m", "sql": "SELECT 2", "outcome": "matched", "rows": [["a row"]]}]
PASSED = [{"name": "solvers_agree", "passed": True, "detail": "Two of three agreed.", "data": {"runs": RUNS}}]
REFUSED = [{"name": "solvers_agree", "passed": False, "detail": "No solver reached it.", "data": {"runs": RUNS}}]


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def connection(db: Session) -> Connection:
    return a_connection(db, "Warehouse")


@pytest.fixture
def editor(db: Session) -> User:
    user = User(email="ada@example.com", name="Ada", password_hash="x", created_at=NOW)
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def task(db: Session, connection: Connection) -> Task:
    """An accepted task, approved at revision 1."""
    return accepted(db, connection, 1)[0]


def asked(db: Session, task: Task, by: User | None = None, at: datetime = NOW, title: str = "Edited") -> TaskEdit:
    who = by.id if by else None
    found = (task.current_revision, title, "A new question?", "SELECT 2", who, at, PATIENCE)
    return task_edits.start(db, task, *found, build_id=BUILD, asked={"models": {}})


def claimed(db: Session, task: Task, by: User | None = None, at: datetime = NOW, title: str = "Edited") -> TaskEdit:
    return task_edits.claim(db, asked(db, task, by, at, title).id, at)


def passes(db: Session, edit: TaskEdit, at: datetime, **found: object) -> TaskRevision | None:
    given = {
        "package": f"packages/c/{edit.id}/{edit.task_id}",
        "result_hash": "h2",
        "snapshot": "s2",
        "shape": "not measured",
        "difficulty": "not measured",
        "tables": ["orders", "customers"],
        "left_outline": True,
        "checks": PASSED,
    }
    return task_edits.accept(db, edit, at, **{**given, **found})  # type: ignore[arg-type]


def refuses(db: Session, edit: TaskEdit, at: datetime, check: str = "solvers_agree") -> bool:
    checks = [{**REFUSED[0], "name": check}]
    return task_edits.refuse(db, edit, at, outcome="unsolved", failed_check=check, reason="No.", checks=checks)


def test_a_passed_edit_becomes_revision_two_and_the_task_as_it_stands(db: Session, task: Task, editor: User) -> None:
    """The revision is numbered 2, made by its editor, the task takes its title and facets, and it waits for review."""
    edit = claimed(db, task, editor)
    assert (edit.status, edit.from_revision, edit.claimed_at) == ("checking", 1, NOW)
    made = passes(db, edit, later(5))
    db.refresh(task)
    db.refresh(edit)
    assert (made.number, made.edit_id, made.made_by, made.left_outline) == (2, edit.id, editor.id, True)
    assert (made.refused_before, made.refused_by_solvers) == (0, 0)
    assert (task.current_revision, task.title, task.shape, task.difficulty, task.tables) == (
        2,
        "Edited",
        "not measured",
        "not measured",
        ["orders", "customers"],
    )
    assert (edit.status, edit.outcome, edit.revision, edit.finished_at) == ("passed", "accepted", 2, later(5))
    assert edit.checks == [{"name": "solvers_agree", "passed": True, "detail": "Two of three agreed."}]
    assert edit.solver_runs == [{"run": 1, "model": "m", "sql": "SELECT 2", "outcome": "matched"}], "and no rows"
    assert (edit.build_id, edit.asked) == (BUILD, {"models": {}})
    listed = tasks.one(db, task.id)
    assert (listed.revision.number, listed.standing) == (2, "waiting"), "revision 1's approval says nothing of 2"
    assert [(h.revision, h.was, h.why, h.by) for h in task_edits.history(db, task.id)] == [
        (2, 1, "edited", editor.id),
        (1, None, "generated", None),
    ]
    assert [r.number for r in task_edits.revisions(db, task.id)] == [2, 1]
    first = task_edits.revision(db, task.id, 1)
    assert (first.title, first.shape, first.difficulty, first.tables, first.edit_id) == (
        "T0",
        "filter",
        "easy",
        ["t"],
        None,
    )


def test_revisions_number_one_two_three_and_each_counts_the_edits_refused_before_it(db: Session, task: Task) -> None:
    """Three refused edits, two by solver agreement, then one that passes: revision 2 says so. Revision 3 starts
    its own count, and an edit that failed or was withdrawn is not counted."""
    refuses(db, claimed(db, task, at=later(1)), later(2))
    refuses(db, claimed(db, task, at=later(3)), later(4), check="every_clause_matters")
    refuses(db, claimed(db, task, at=later(5)), later(6))
    assert task_edits.withdraw(db, asked(db, task, at=later(7)), later(8))
    second = passes(db, claimed(db, task, at=later(9)), later(10))
    assert (second.number, second.refused_before, second.refused_by_solvers) == (2, 3, 2)
    db.refresh(task)

    assert task_edits.fail(db, claimed(db, task, at=later(11)), later(12), task_edits.UNEXPECTED, "Something broke.")
    refuses(db, claimed(db, task, at=later(13)), later(14), check="joins_are_sound")
    third = passes(db, claimed(db, task, at=later(15)), later(16))
    assert (third.number, third.refused_before, third.refused_by_solvers) == (3, 1, 0)
    statuses = [e.status for e in task_edits.of_task(db, task.id)]
    assert statuses == ["passed", "refused", "failed", "passed", "failed", "refused", "refused", "refused"]


def test_a_refused_edit_changes_nothing_and_keeps_the_checks_sentence_without_its_data(db: Session, task: Task) -> None:
    """The task stays at revision 1 and approved; the edit says which check refused it and why, and holds no rows."""
    edit = claimed(db, task)
    assert refuses(db, edit, later(1))
    db.refresh(task)
    db.refresh(edit)
    assert task.current_revision == 1 and task.title == "T0" and tasks.one(db, task.id).standing == "approved"
    assert (edit.status, edit.outcome, edit.failed_check, edit.reason, edit.revision) == (
        "refused",
        "unsolved",
        "solvers_agree",
        "No.",
        None,
    )
    assert edit.checks == [{"name": "solvers_agree", "passed": False, "detail": "No solver reached it."}]
    assert db.scalar(select(func.count()).select_from(TaskRevision)) == 1
    assert not refuses(db, edit, later(2)), "an edit is decided once"
    assert passes(db, edit, later(3)) is None


def test_a_second_edit_of_a_task_under_way_is_refused_until_the_first_is_decided(db: Session, task: Task) -> None:
    """Queued, then being checked: no second edit. Decided: the next is taken. Only one caller claims an edit."""
    first = asked(db, task)
    with pytest.raises(AlreadyEditing):
        asked(db, task, at=later(1))
    assert task_edits.unfinished(db, task.id, later(3600), PATIENCE).id == first.id, "a queued edit waits"
    mine = task_edits.claim(db, first.id, later(3600))
    assert mine is not None and task_edits.claim(db, first.id, later(3601)) is None
    with pytest.raises(AlreadyEditing):
        asked(db, task, at=later(3602))
    refuses(db, mine, later(3603))
    assert task_edits.unfinished(db, task.id, later(3604), PATIENCE) is None
    assert asked(db, task, at=later(3604)).status == "queued"


def test_an_edit_not_heard_from_reads_as_failed_and_gives_up_its_place(db: Session, task: Task) -> None:
    """Past the time allowed, a check under way is shown as failed, the next edit is taken, and the first's
    late answer is not written."""
    silent = claimed(db, task)
    assert task_edits.as_read(silent, later(899), PATIENCE)[0] == "checking"
    status, outcome, said = task_edits.as_read(silent, later(901), PATIENCE)
    assert (status, outcome) == ("failed", "did_not_finish") and "15 minutes" in said
    assert task_edits.unfinished(db, task.id, later(901), PATIENCE) is None
    following = asked(db, task, at=later(902))
    db.refresh(silent)
    assert (silent.status, silent.outcome) == ("failed", "did_not_finish") and following.status == "queued"
    assert passes(db, silent, later(903)) is None and not refuses(db, silent, later(903))
    db.refresh(task)
    assert task.current_revision == 1
    assert EditPatience.from_env({"GTF_EDIT_CHECKING_SECONDS": "60"}).checking == timedelta(seconds=60)
    with pytest.raises(ValueError, match="GTF_EDIT_CHECKING_SECONDS"):
        EditPatience.from_env({"GTF_EDIT_CHECKING_SECONDS": "soon"})


def test_an_edit_waiting_for_the_runner_is_withdrawn_and_one_taken_up_is_not(db: Session, task: Task) -> None:
    """Withdrawn while queued: failed, saying so, and never claimed. Once it is being checked it runs to its end."""
    waiting = asked(db, task)
    assert task_edits.withdraw(db, waiting, later(1))
    db.refresh(waiting)
    assert (waiting.status, waiting.outcome) == ("failed", "withdrawn")
    assert task_edits.claim(db, waiting.id, later(2)) is None
    taken = claimed(db, task, at=later(3))
    assert not task_edits.withdraw(db, taken, later(4))


@pytest.mark.parametrize(
    ("title", "question", "sql", "revision", "said"),
    [
        (" ", "Q?", "SELECT 1", 1, "needs a title"),
        ("T", "", "SELECT 1", 1, "needs a question"),
        ("T", "Q?", "  ", 1, "needs SQL"),
        ("T" * 201, "Q?", "SELECT 1", 1, "title can be at most 200"),
        ("T", "Q" * 4001, "SELECT 1", 1, "question can be at most 4,000"),
        ("T", "Q?", "S" * 20001, 1, "SQL can be at most 20,000"),
        ("T", "Q?", "SELECT 1", 2, "it is at revision 1"),
    ],
)
def test_an_edit_that_cannot_be_taken_says_why_and_writes_nothing(
    db: Session, task: Task, title: str, question: str, sql: str, revision: int, said: str
) -> None:
    """An empty or over-long field, and a revision that is not the current one."""
    with pytest.raises(InvalidEdit, match=said):
        task_edits.start(db, task, revision, title, question, sql, None, NOW, PATIENCE, build_id=BUILD)
    assert db.scalar(select(func.count()).select_from(TaskEdit)) == 0


def test_restoring_moves_what_is_current_adds_no_revision_and_keeps_each_revisions_reviews(
    db: Session, task: Task, editor: User
) -> None:
    """Back to revision 1: the task is as it was and still approved. Forward to 2 again: it stands as 2 was reviewed."""
    passes(db, claimed(db, task), later(1))
    db.refresh(task)
    tasks.review(db, task, 2, "rejected", "trivial", "", editor.id, later(2))
    restored = task_edits.restore(db, task.id, 1, editor.id, later(3), PATIENCE)
    db.refresh(task)
    assert restored.number == 1 and (task.current_revision, task.title, task.shape, task.tables) == (
        1,
        "T0",
        "filter",
        ["t"],
    )
    assert tasks.one(db, task.id).standing == "approved"
    assert db.scalar(select(func.count()).select_from(TaskRevision)) == 2
    task_edits.restore(db, task.id, 2, None, later(4), PATIENCE)
    db.refresh(task)
    assert (task.current_revision, task.title, tasks.one(db, task.id).standing) == (2, "Edited", "rejected")
    assert [(h.revision, h.was, h.why) for h in task_edits.history(db, task.id)] == [
        (2, 1, "restored"),
        (1, 2, "restored"),
        (2, 1, "edited"),
        (1, None, "generated"),
    ]
    # The next edit starts from the restored revision and is numbered after the highest, not after the current.
    task_edits.restore(db, task.id, 1, None, later(5), PATIENCE)
    db.refresh(task)
    assert passes(db, claimed(db, task, at=later(6)), later(7)).number == 3


def test_a_restore_is_refused_for_no_such_revision_the_current_one_and_while_an_edit_is_under_way(
    db: Session, task: Task
) -> None:
    """Each says why, and what is current does not move."""
    with pytest.raises(InvalidRestore, match="no such revision"):
        task_edits.restore(db, task.id, 2, None, NOW, PATIENCE)
    with pytest.raises(InvalidRestore, match="already the task as it stands"):
        task_edits.restore(db, task.id, 1, None, NOW, PATIENCE)
    passes(db, claimed(db, task), later(1))
    db.refresh(task)
    asked(db, task, at=later(2))
    with pytest.raises(InvalidRestore, match="waiting or being checked"):
        task_edits.restore(db, task.id, 1, None, later(3), PATIENCE)
    assert len(task_edits.history(db, task.id)) == 2


def test_an_edit_whose_starting_revision_is_no_longer_current_makes_no_revision(db: Session, task: Task) -> None:
    """The task moved while the edit was checked: the edit fails saying so, though every check passed."""
    passes(db, claimed(db, task), later(1))
    db.refresh(task)
    edit = claimed(db, task, at=later(2))
    # What a restore does, written directly: a restore itself is refused while an edit is under way.
    task.current_revision = 1
    db.flush()
    assert passes(db, edit, later(3)) is None
    db.refresh(edit)
    assert (edit.status, edit.outcome) == ("failed", "task_changed")
    assert "now at revision 1" in edit.reason and "started from revision 2" in edit.reason
    assert db.scalar(select(func.count()).select_from(TaskRevision)) == 2


def test_an_edit_of_another_task_is_not_found(db: Session, connection: Connection) -> None:
    """An edit is read through its task."""
    one, two = accepted(db, connection, 2)
    edit = asked(db, one)
    assert task_edits.one(db, one.id, edit.id).id == edit.id and task_edits.one(db, two.id, edit.id) is None
    assert task_edits.revision(db, two.id, 2) is None


def test_a_set_holding_an_edited_task_does_not_freeze_until_it_is_approved_again(
    db: Session, connection: Connection
) -> None:
    """The new revision waits for review, so the set says the task is not approved; approved again, it freezes at 2."""
    (task,) = accepted(db, connection, 1)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [task.id], None, later(1))
    passes(db, claimed(db, task, at=later(2)), later(3))
    db.refresh(task)
    assert [e.standing for e in task_sets.not_approved(db, found.id)] == ["waiting"]
    with pytest.raises(task_sets.SetError, match="1 task is not approved"):
        task_sets.freeze(db, found, "", facts([task]), None, later(4))
    tasks.review(db, task, 2, "approved", "", "", None, later(5))
    version = task_sets.freeze(db, found, "", facts([task]), None, later(6))
    assert [i.revision_number for i in task_sets.version_items(db, version.id)] == [2]


def test_a_frozen_version_and_an_evaluation_are_as_they_were_after_their_task_is_edited_and_restored(
    db: Session, connection: Connection
) -> None:
    """Version 1 holds revision 1 and an evaluation of it has its figures; an edit and a restore change neither."""
    (task,) = accepted(db, connection, 1)
    found = task_sets.create(db, connection.id, "Baseline", "", None, NOW)
    task_sets.add(db, found, [task.id], None, later(1))
    version = task_sets.freeze(db, found, "", facts([task]), None, later(2))
    solvers = [{"show": "schema only", "provider": "ollama", "model": "m"}]
    evaluation = evaluations.start(db, connection.id, version.id, connection.id, solvers, None, later(3))
    mine = evaluations.claim(db, evaluation.id, later(3), evaluations.RunPatience())
    evaluations.store_tasks(db, mine, later(3), 1)
    evaluations.decide_task(db, mine, 1, later(3), True)
    attempt = {"solved": True, "outcome": "solved", "sql": "SELECT 1", "shown": ["t"], "covered": True}
    evaluations.record_attempt(db, mine, 1, 0, later(3), provider="ollama", model="m", **attempt)
    evaluations.finish(db, mine, later(4), "finished")

    def as_it_is() -> tuple:
        db.expire_all()
        held = [
            (i.task_id, i.revision_number, i.title, i.content_hash) for i in task_sets.version_items(db, version.id)
        ]
        packages = [r.package for r in task_sets.revisions_of(db, version.id)]
        return held, packages, task_sets.version(db, found.id, 1).fingerprint, evaluations.figures(db, [evaluation])

    before = as_it_is()
    passes(db, claimed(db, task, at=later(5)), later(6))
    assert as_it_is() == before
    task_edits.restore(db, task.id, 1, None, later(7), PATIENCE)
    assert as_it_is() == before and before[0][0][1] == 1
