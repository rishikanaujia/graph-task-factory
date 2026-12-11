"""Task sets: working lists of approved tasks of one connection (docs/product/R1.md).

A set is where tasks are gathered before a version is frozen. Three rules are
kept here, where every caller meets them:

- **Only approved tasks are added.** A task that is waiting for review, or was
  rejected in review, is refused. One that is rejected after it was added stays
  in the list, where the set's page says so.
- **Every task is of the set's connection.** A version is answered on one
  database.
- **A set holds at most `MAX_TASKS`.**
- **Freezing makes a version that is never changed.** It takes each task's
  current revision, in the set's order, and refuses an empty set and a task
  that is not approved.

Nothing here commits.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal import data_checks, tasks
from graph_task_factory.dal.models import TaskRevision, TaskSet, TaskSetItem, TaskSetVersion, TaskSetVersionItem
from graph_task_factory.dal.tasks import Listed

# The most tasks in a set: what one download holds (`utils.package_view.MAX_ARCHIVE`). A guess.
MAX_TASKS = 500
# The longest name and note. Bounds: a name is a few words, a note a few sentences.
MAX_NAME, MAX_NOTE = 120, 2000


class SetError(Exception):
    """A change to a set that was refused. The message says why, for the person who asked."""


def _named(db: Session, connection_id: uuid.UUID, name: str, but: uuid.UUID | None = None) -> bool:
    taken = select(TaskSet.id).where(TaskSet.connection_id == connection_id, func.lower(TaskSet.name) == name.lower())
    if but is not None:
        taken = taken.where(TaskSet.id != but)
    return db.scalar(taken) is not None


def _checked(name: str, note: str) -> tuple[str, str]:
    name, note = " ".join(name.split()), note.strip()
    if not name:
        raise SetError("A task set needs a name.")
    if len(name) > MAX_NAME:
        raise SetError(f"A name can be at most {MAX_NAME} characters.")
    if len(note) > MAX_NOTE:
        raise SetError(f"A note can be at most {MAX_NOTE:,} characters.")
    return name, note


def create(db: Session, connection_id: uuid.UUID, name: str, note: str, by: uuid.UUID | None, at: datetime) -> TaskSet:
    """Make an empty set for a connection. Its name is its own among that connection's sets, whatever the case."""
    name, note = _checked(name, note)
    if _named(db, connection_id, name):
        raise SetError(f"This connection already has a task set called {name!r}.")
    made = TaskSet(connection_id=connection_id, name=name, note=note, created_by=by, created_at=at, changed_at=at)
    try:
        with db.begin_nested():
            db.add(made)
    except IntegrityError as e:
        raise SetError(f"This connection already has a task set called {name!r}.") from e
    return made


def change(db: Session, found: TaskSet, name: str, note: str, at: datetime) -> bool:
    """Rename a set or change its note. False when both are as they were."""
    name, note = _checked(name, note)
    if (name, note) == (found.name, found.note):
        return False
    if _named(db, found.connection_id, name, but=found.id):
        raise SetError(f"This connection already has a task set called {name!r}.")
    found.name, found.note, found.changed_at = name, note, at
    db.flush()
    return True


def remove(db: Session, found: TaskSet) -> None:
    """Delete a set and its list. Its tasks are untouched.

    Refused for a set that has a version: a version is meant to last, and an
    evaluation points at it.
    """
    frozen = db.scalar(select(func.count()).select_from(TaskSetVersion).where(TaskSetVersion.set_id == found.id))
    if frozen:
        kept = "a version, which is kept" if frozen == 1 else f"{frozen} versions, which are kept"
        raise SetError(f"This set has {kept}. It can be renamed and emptied, not deleted.")
    db.delete(found)
    db.flush()


def size(db: Session, set_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(TaskSetItem).where(TaskSetItem.set_id == set_id)) or 0


def add(db: Session, found: TaskSet, task_ids: list[uuid.UUID], by: uuid.UUID | None, at: datetime) -> int:
    """Add tasks to a set. Returns how many were added: one already there is not added again.

    All or nothing: raises `SetError`, naming how many and why, when any is not
    a task of the set's connection, is not approved, or the set would hold more
    than it may.
    """
    wanted = list(dict.fromkeys(task_ids))
    known = tasks.by_ids(db, wanted)
    elsewhere = [t for t in wanted if t not in known or known[t].task.connection_id != found.connection_id]
    if elsewhere:
        raise SetError(f"{_count(len(elsewhere))} not of this set's connection: a set holds tasks of one connection.")
    unapproved = [t for t in wanted if known[t].standing != tasks.APPROVED]
    if unapproved:
        raise SetError(f"{_count(len(unapproved))} not approved. Only approved tasks are gathered into a set.")
    there = set(db.scalars(select(TaskSetItem.task_id).where(TaskSetItem.set_id == found.id)))
    new = [t for t in wanted if t not in there]
    if len(there) + len(new) > MAX_TASKS:
        raise SetError(f"A task set holds at most {MAX_TASKS} tasks.")
    if not new:
        return 0
    # The set's row is locked, so that two people adding at once are placed one after the other.
    db.execute(select(TaskSet.id).where(TaskSet.id == found.id).with_for_update())
    last = db.scalar(select(func.max(TaskSetItem.place)).where(TaskSetItem.set_id == found.id)) or 0
    rows = [
        {"set_id": found.id, "task_id": t, "place": last + n, "added_by": by, "added_at": at}
        for n, t in enumerate(new, 1)
    ]
    db.execute(insert(TaskSetItem).values(rows).on_conflict_do_nothing())
    found.changed_at = at
    db.flush()
    return len(new)


def _count(n: int) -> str:
    return "1 task is" if n == 1 else f"{n} tasks are"


def take_out(db: Session, found: TaskSet, task_id: uuid.UUID, at: datetime) -> bool:
    """Remove a task from a set. False when it was not in it."""
    gone = db.execute(delete(TaskSetItem).where(TaskSetItem.set_id == found.id, TaskSetItem.task_id == task_id))
    if gone.rowcount != 1:
        return False
    found.changed_at = at
    db.flush()
    return True


def items(db: Session, set_id: uuid.UUID) -> list[Listed]:
    """A set's tasks in the order they were added, each with its current revision and how it stands in review."""
    order = list(
        db.scalars(select(TaskSetItem.task_id).where(TaskSetItem.set_id == set_id).order_by(TaskSetItem.place))
    )
    known = tasks.by_ids(db, order)
    return [known[t] for t in order if t in known]


def of_connections(db: Session, connection_ids: list[uuid.UUID]) -> list[tuple[TaskSet, int]]:
    """The sets of some connections with how many tasks each holds, the most recently changed first."""
    if not connection_ids:
        return []
    held = select(TaskSetItem.set_id, func.count().label("n")).group_by(TaskSetItem.set_id).subquery()
    rows = db.execute(
        select(TaskSet, func.coalesce(held.c.n, 0))
        .outerjoin(held, held.c.set_id == TaskSet.id)
        .where(TaskSet.connection_id.in_(connection_ids))
        .order_by(TaskSet.changed_at.desc(), TaskSet.id)
    )
    return [(found, n) for found, n in rows]


def holding(db: Session, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[TaskSet]]:
    """For each of some tasks, the sets it is in, by name."""
    if not task_ids:
        return {}
    rows = db.execute(
        select(TaskSetItem.task_id, TaskSet)
        .join(TaskSet, TaskSet.id == TaskSetItem.set_id)
        .where(TaskSetItem.task_id.in_(task_ids))
        .order_by(TaskSet.name)
    )
    found: dict[uuid.UUID, list[TaskSet]] = {}
    for task_id, held in rows:
        found.setdefault(task_id, []).append(held)
    return found


@dataclass(frozen=True)
class Frozen:
    """One task as a version is to hold it: what the caller found out about its package."""

    task_id: uuid.UUID
    # The hash of its expected result, and of its question, SQL and result together, as its package has them.
    result_hash: str
    content_hash: str
    # Whether its tables were as its package recorded them, as far as the graph knows: unchanged, changed, not_known.
    data_state: str = "not_known"


def fingerprint(lines: list[tuple[uuid.UUID, int, str]]) -> str:
    """A version's fingerprint: a hash over its tasks in order, each as its id, revision and content hash."""
    text = "".join(f"{task_id} {revision} {content_hash}\n" for task_id, revision, content_hash in lines)
    return hashlib.sha256(text.encode()).hexdigest()


def not_approved(db: Session, set_id: uuid.UUID) -> list[Listed]:
    """The set's tasks that stop it being frozen: those waiting for review or rejected in review."""
    return [entry for entry in items(db, set_id) if entry.standing != tasks.APPROVED]


def stale(db: Session, set_id: uuid.UUID, held: list[Listed] | None = None) -> list[Listed]:
    """The set's tasks that are known to be stale: the latest check of each one's current revision found that
    its reference SQL no longer returns its result. They stop the set being frozen (docs/product/R5.md).

    A task that was never checked is not among them: what is not known does not refuse.
    """
    held = held if held is not None else items(db, set_id)
    known = data_checks.stale_among(db, [entry.revision.id for entry in held])
    return [entry for entry in held if entry.revision.id in known]


def freeze(
    db: Session, found: TaskSet, note: str, facts: list[Frozen], by: uuid.UUID | None, at: datetime
) -> TaskSetVersion:
    """Make the set's next version from its tasks as they stand. Raises `SetError` when it cannot be frozen.

    `facts` is what the caller found out about each task's package, one for
    every task of the set: freezing is refused when one is missing, since a
    version must be able to give every task it lists.
    """
    note = note.strip()
    if len(note) > MAX_NOTE:
        raise SetError(f"A note can be at most {MAX_NOTE:,} characters.")
    # The set's row is locked: two people freezing at once make two versions, one after the other.
    db.execute(select(TaskSet.id).where(TaskSet.id == found.id).with_for_update())
    held = items(db, found.id)
    if not held:
        raise SetError("The set is empty. Add approved tasks to it.")
    waiting = [e for e in held if e.standing != tasks.APPROVED]
    if waiting:
        raise SetError(f"{_count(len(waiting))} not approved. Review or take out what is not, then freeze.")
    gone_stale = stale(db, found.id, held)
    if gone_stale:
        # A task no solver could be judged on: its recorded result is no longer what its SQL returns.
        raise SetError(f"{_count(len(gone_stale))} stale. Re-validate or take out what is stale, then freeze.")
    known = {f.task_id: f for f in facts}
    unread = [e for e in held if e.task.id not in known]
    if unread:
        raise SetError(f"The package of {_count(len(unread)).replace(' is', '').replace(' are', '')} was not checked.")
    last = db.scalar(select(func.max(TaskSetVersion.number)).where(TaskSetVersion.set_id == found.id)) or 0
    lines = [(e.task.id, e.revision.number, known[e.task.id].content_hash) for e in held]
    version = TaskSetVersion(
        set_id=found.id,
        number=last + 1,
        set_name=found.name,
        note=note,
        fingerprint=fingerprint(lines),
        task_count=len(held),
        frozen_by=by,
        frozen_at=at,
    )
    db.add(version)
    db.flush()
    db.add_all(
        TaskSetVersionItem(
            version_id=version.id,
            place=place,
            task_id=entry.task.id,
            revision_id=entry.revision.id,
            revision_number=entry.revision.number,
            result_hash=known[entry.task.id].result_hash,
            content_hash=known[entry.task.id].content_hash,
            title=entry.task.title,
            shape=entry.task.shape,
            difficulty=entry.task.difficulty,
            data_state=known[entry.task.id].data_state,
        )
        for place, entry in enumerate(held, 1)
    )
    db.flush()
    return version


def versions(db: Session, set_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[TaskSetVersion]]:
    """Each set's versions, the latest first."""
    if not set_ids:
        return {}
    found: dict[uuid.UUID, list[TaskSetVersion]] = {}
    rows = db.scalars(
        select(TaskSetVersion).where(TaskSetVersion.set_id.in_(set_ids)).order_by(TaskSetVersion.number.desc())
    )
    for version in rows:
        found.setdefault(version.set_id, []).append(version)
    return found


def version(db: Session, set_id: uuid.UUID, number: int) -> TaskSetVersion | None:
    return db.scalar(select(TaskSetVersion).where(TaskSetVersion.set_id == set_id, TaskSetVersion.number == number))


def version_items(db: Session, version_id: uuid.UUID) -> list[TaskSetVersionItem]:
    """A version's tasks in the order they were frozen in."""
    return list(
        db.scalars(
            select(TaskSetVersionItem)
            .where(TaskSetVersionItem.version_id == version_id)
            .order_by(TaskSetVersionItem.place)
        )
    )


def revisions_of(db: Session, version_id: uuid.UUID) -> list[TaskRevision]:
    """The revisions a version holds."""
    held = select(TaskSetVersionItem.revision_id).where(TaskSetVersionItem.version_id == version_id)
    return list(db.scalars(select(TaskRevision).where(TaskRevision.id.in_(held))))
