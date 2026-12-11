"""Task sets, as the API handles them: made, changed, filled and emptied, each with its audit entry
(docs/product/R1.md).

The rules of a set are in `dal/task_sets.py`. Here a refusal becomes an answer
for the person who asked, and every change is recorded. Nothing here commits.

**What stops a set being frozen** is worked out from the set as it stands, so
that its page can say before anyone presses the button: an empty set, and tasks
that are no longer approved.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, task_sets, workspace_settings
from graph_task_factory.dal import tasks as task_records
from graph_task_factory.dal.models import Connection, TaskSet, TaskSetVersion, User
from graph_task_factory.dal.tasks import Listed
from graph_task_factory.server import audit, data_checks
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.graphs import GraphReader, PackageUnreadable
from graph_task_factory.server.tasks import place, table_state
from graph_task_factory.utils import export_records
from graph_task_factory.utils.package_view import (
    ArchiveItem,
    ExportRequest,
    GraphStateView,
    PackageCheck,
    TableStateView,
)

# How a version's fingerprint is made, as every file that carries one says.
FINGERPRINT_OF = "sha256 over one line for each task in order: '<task id> <revision> <content sha256>\\n'"


def _refused(error: task_sets.SetError) -> ApiError:
    return ApiError(422, "invalid_task_set", str(error))


def _record(
    db: Db, connection: Connection, found: TaskSet, action: str, actor: User, at: datetime, **details: Any
) -> None:
    audit.record(
        db,
        at=at,
        actor=actor,
        action=action,
        workspace_id=connection.workspace_id,
        target=found.name,
        details={"id": str(found.id), "connection": connection.name} | details,
    )


def create(db: Db, connection: Connection, name: str, note: str, *, actor: User, at: datetime) -> TaskSet:
    try:
        made = task_sets.create(db, connection.id, name, note, actor.id, at)
    except task_sets.SetError as e:
        raise _refused(e) from e
    _record(db, connection, made, "task_set.created", actor, at)
    return made


def change(db: Db, connection: Connection, found: TaskSet, name: str, note: str, *, actor: User, at: datetime) -> None:
    was = found.name
    try:
        changed = task_sets.change(db, found, name, note, at)
    except task_sets.SetError as e:
        raise _refused(e) from e
    if changed:
        # Whether the note changed, not what it says: a note may quote the database.
        _record(db, connection, found, "task_set.changed", actor, at, was=was)


def delete(db: Db, connection: Connection, found: TaskSet, *, actor: User, at: datetime) -> None:
    """Delete a set that was never frozen. One with a version is kept, and the refusal says so."""
    held, name, set_id = task_sets.size(db, found.id), found.name, found.id
    try:
        task_sets.remove(db, found)
    except task_sets.SetError as e:
        raise ApiError(409, "has_versions", str(e)) from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="task_set.deleted",
        workspace_id=connection.workspace_id,
        target=name,
        details={"id": str(set_id), "connection": connection.name, "tasks": held},
    )


def add(db: Db, connection: Connection, found: TaskSet, task_ids: list[uuid.UUID], *, actor: User, at: datetime) -> int:
    try:
        added = task_sets.add(db, found, task_ids, actor.id, at)
    except task_sets.SetError as e:
        raise _refused(e) from e
    if added:
        _record(db, connection, found, "task_set.tasks_added", actor, at, added=added)
    return added


def take_out(db: Db, connection: Connection, found: TaskSet, task_id: uuid.UUID, *, actor: User, at: datetime) -> bool:
    removed = task_sets.take_out(db, found, task_id, at)
    if removed:
        _record(db, connection, found, "task_set.task_removed", actor, at, task=str(task_id))
    return removed


def _it(one: bool) -> str:
    return "it" if one else "them"


def blockers(items: list[Listed], stale: list[uuid.UUID] | None = None) -> list[dict[str, Any]]:
    """What stops the set being frozen as it stands, each as one word, a sentence and the tasks it is about.

    `stale` are the tasks known to be stale: their reference SQL no longer returns their recorded result.
    """
    if not items:
        return [{"code": "empty", "message": "The set is empty. Add approved tasks to it.", "task_ids": []}]
    found = []
    if stale:
        one = len(stale) == 1
        counted = "1 task is" if one else f"{len(stale)} tasks are"
        said = (
            f"{counted} stale: {'its' if one else 'their'} reference SQL no longer returns "
            f"{'the result it was' if one else 'the results they were'} validated with. "
            f"Re-validate {_it(one)}, or take {_it(one)} out."
        )
        found.append({"code": "stale", "message": said, "task_ids": list(stale)})
    waiting = [e.task.id for e in items if e.standing == task_records.WAITING]
    rejected = [e.task.id for e in items if e.standing == task_records.REJECTED]
    if waiting:
        one = len(waiting) == 1
        counted = "1 task is" if one else f"{len(waiting)} tasks are"
        said = f"{counted} waiting for review. Review {_it(one)}, or take {_it(one)} out."
        found.append({"code": "waiting_for_review", "message": said, "task_ids": waiting})
    if rejected:
        one = len(rejected) == 1
        counted = "1 task was" if one else f"{len(rejected)} tasks were"
        found.append(
            {
                "code": "rejected_in_review",
                "message": f"{counted} rejected in review. Take {_it(one)} out.",
                "task_ids": rejected,
            }
        )
    return found


def notes(db: Db, connection: Connection, items: list[Listed], stale: list[uuid.UUID]) -> list[dict[str, Any]]:
    """What a person freezing should know and that does not stop it: the tasks not checked since the
    connection's graph was last built. A check is only ever true as of when it ran, so what is not known is
    said and not refused (docs/product/R5.md). Tasks already known to be stale are not named twice."""
    graph = builds.current(db, [connection.id]).get(connection.id)
    since = graph.finished_at if graph is not None else None
    unchecked = [t for t in data_checks.not_checked_lately(db, connection.id, items, since) if t not in stale]
    if not unchecked:
        return []
    one = len(unchecked) == 1
    counted = "1 task has" if one else f"{len(unchecked)} tasks have"
    when = "since the graph was last built" if since is not None else "since it was validated"
    said = f"{counted} not been checked {when}. Its data may have changed; check {_it(one)} now to find out."
    if not one:
        said = f"{counted} not been checked {when}. Their data may have changed; check them now to find out."
    return [{"code": "not_checked_lately", "message": said, "task_ids": unchecked}]


@dataclass(frozen=True)
class Checked:
    """What is known of one task of a set before it is frozen: can its package be read, and has its data changed."""

    task_id: uuid.UUID
    # Empty when its package can be read and is as it was when the task was accepted.
    problem: str
    # The hash of its expected result, as its package has it. Empty when the package cannot be read.
    result_hash: str
    # unchanged, changed or not_known: whether the tables it reads are as its package recorded them, as far
    # as the connection's graph knows. A graph is as fresh as its last build.
    data_state: str
    detail: str
    # The hash of its question, SQL and result together. Empty when the package cannot be read.
    content_hash: str = ""


def _item(entry: Listed, **more: Any) -> ArchiveItem | None:
    ids = place(entry.revision)
    if ids is None:
        return None
    return ArchiveItem(connection_id=ids[0], run_id=ids[1], task_id=ids[2], id=entry.task.id, **more)


def check(db: Db, reader: GraphReader, connection: Connection, held: list[Listed]) -> list[Checked]:
    """Look at every task's package through the reader, and compare its tables with the graph as last built.

    One question to the reader for all the packages, and one for the state of
    all their tables. Raises `ApiError` when the reader cannot be asked.
    """
    items = {entry.task.id: _item(entry) for entry in held}
    asked = [item for item in items.values() if item is not None]
    answered = {c.id: c for c in reader.check(asked)} if asked else {}

    record = builds.current(db, [connection.id]).get(connection.id)
    names = sorted({t.name for c in answered.values() for t in c.tables})
    now: dict[str, TableStateView] = {}
    compared = False
    if record is not None and names:
        try:
            state = reader.ask(connection.id, record.id, "state", GraphStateView, table=names)
            now, compared = {t.name: t for t in state.tables}, True
        except ApiError:
            # The graph cannot be read just now: what has changed is then not known, and is said so.
            compared = False

    found = []
    for entry in held:
        answer = answered.get(entry.task.id)
        if items[entry.task.id] is None or answer is None:
            found.append(Checked(entry.task.id, "Its package is not where a package can be.", "", "not_known", ""))
            continue
        if answer.problem:
            found.append(Checked(entry.task.id, answer.problem, "", "not_known", ""))
            continue
        recorded = entry.revision.result_hash
        if recorded is not None and recorded != answer.result_fingerprint:
            said = "Its package is not as it was when the task was accepted."
            found.append(Checked(entry.task.id, said, "", "not_known", ""))
            continue

        def readable(state: str, detail: str, answer: PackageCheck = answer, entry: Listed = entry) -> Checked:
            return Checked(entry.task.id, "", answer.result_fingerprint, state, detail, answer.content_fingerprint)

        if not compared:
            found.append(readable("not_known", "There is no graph to compare with."))
            continue
        states = [table_state(then, now.get(then.name)) for then in answer.tables]
        changed = [s for s in states if s.state in ("changed", "not_in_graph")]
        if changed:
            found.append(readable("changed", "; ".join(f"{s.name}: {s.detail}" for s in changed)))
        elif states and all(s.state == "unchanged" for s in states):
            found.append(readable("unchanged", ""))
        else:
            found.append(readable("not_known", "Its tables' state was not recorded."))
    return found


def freeze(
    db: Db, reader: GraphReader, connection: Connection, found: TaskSet, note: str, *, actor: User, at: datetime
) -> TaskSetVersion:
    """Make the set's next version, with its audit entry. Does not commit.

    Refused, saying which and why, for an empty set, a task that is not
    approved, and a task whose package cannot be read: a version must be able
    to give every task it lists.
    """
    held = task_sets.items(db, found.id)
    stopping = blockers(held, [entry.task.id for entry in task_sets.stale(db, found.id, held)])
    if stopping:
        raise ApiError(409, "cannot_freeze", " ".join(b["message"] for b in stopping))
    checked = check(db, reader, connection, held)
    unreadable = [c for c in checked if c.problem]
    if unreadable:
        one = len(unreadable) == 1
        counted = "1 task's package" if one else f"The packages of {len(unreadable)} tasks"
        raise ApiError(409, "cannot_freeze", f"{counted} cannot be read. Take {_it(one)} out, then freeze.")
    facts = [task_sets.Frozen(c.task_id, c.result_hash, c.content_hash, c.data_state) for c in checked]
    try:
        version = task_sets.freeze(db, found, note, facts, actor.id, at)
    except task_sets.SetError as e:
        # The set changed between looking and freezing: said as any other refusal to freeze.
        raise ApiError(409, "cannot_freeze", str(e)) from e
    _record(
        db,
        connection,
        found,
        "task_set.frozen",
        actor,
        at,
        version=version.number,
        tasks=version.task_count,
        fingerprint=version.fingerprint,
    )
    return version


def manifest(connection: Connection, version: TaskSetVersion, frozen_by: str | None) -> dict[str, Any]:
    """What a version's archive says of itself. The tasks are added by the reader, as it copies them."""
    return {
        "task_set": version.set_name,
        "version": version.number,
        "connection": connection.name,
        "frozen_at": version.frozen_at.isoformat(),
        "frozen_by": frozen_by,
        "note": version.note,
        "fingerprint": version.fingerprint,
        "fingerprint_of": FINGERPRINT_OF,
    }


def _items(db: Db, version: TaskSetVersion) -> list[ArchiveItem]:
    """A version's tasks as the reader is asked for them: each package's place and the hash it must have."""
    revisions = {r.id: r for r in task_sets.revisions_of(db, version.id)}
    items = []
    for held in task_sets.version_items(db, version.id):
        revision = revisions.get(held.revision_id)
        ids = place(revision) if revision is not None else None
        if ids is None:
            raise ApiError(409, "version_incomplete", f"Task {held.place} of this version has no package to give.")
        items.append(
            ArchiveItem(
                connection_id=ids[0],
                run_id=ids[1],
                task_id=ids[2],
                id=held.task_id,
                expected=held.content_hash,
                revision=held.revision_number,
            )
        )
    return items


def export(
    db: Db,
    reader: GraphReader,
    connection: Connection,
    found: TaskSet,
    version: TaskSetVersion,
    asked: dict[str, Any],
    *,
    actor: User,
    at: datetime,
) -> tuple[bytes, export_records.Choices]:
    """A version as benchmark-style records in one archive, with the audit entry. Does not commit.

    `asked` has `format`, `sql`, `results` and `db_id`; an empty `db_id` is
    the database's own name, made into one an export can carry. Refused, with
    why, for a format or a name that is not one. Each package is checked
    against the version's record, as for a download.

    The export names no person and no connection: `db_id` is the one name in it.
    """
    try:
        named = asked["db_id"] or export_records.db_id_from(connection.database)
        choices = export_records.Choices(asked["format"], asked["sql"], asked["results"], named)
    except export_records.ExportError as e:
        raise ApiError(422, "invalid_export", str(e)) from e
    items = _items(db, version)
    graph = builds.current(db, [connection.id]).get(connection.id)
    wanted = ExportRequest(
        items=items,
        format=choices.format,
        sql=choices.sql,
        results=choices.results,
        db_id=choices.db_id,
        source={
            "kind": "a frozen version of a task set",
            "set": version.set_name,
            "version": version.number,
            "frozen_at": version.frozen_at.isoformat(),
            "fingerprint": version.fingerprint,
            "fingerprint_of": FINGERPRINT_OF,
            "approved_in_review": True,
        },
        made_at=at.isoformat(timespec="seconds"),
        build_id=graph.id if graph is not None else None,
        hide_personal_names=workspace_settings.personal_data(db, connection.workspace_id).hide_names,
    )
    try:
        held_bytes = reader.export(wanted)
    except PackageUnreadable as e:
        raise ApiError(409, "version_incomplete", f"This version cannot be given whole: {e}") from e
    _record(
        db,
        connection,
        found,
        "task_set.version_exported",
        actor,
        at,
        version=version.number,
        tasks=len(items),
        bytes=len(held_bytes),
        format=choices.format,
        db_id=choices.db_id,
        left_out=choices.left_out,
    )
    return held_bytes, choices


def download(
    db: Db,
    reader: GraphReader,
    connection: Connection,
    found: TaskSet,
    version: TaskSetVersion,
    frozen_by: str | None,
    *,
    actor: User,
    at: datetime,
) -> bytes:
    """A version's packages and `version.json` as one archive, with the audit entry. Does not commit.

    Each package is checked against the hash the version recorded. One that is
    missing, damaged or changed fails the download: a version with a task
    missing or altered is not that version.
    """
    items = _items(db, version)
    try:
        held_bytes = reader.archive(items, strict=True, manifest=manifest(connection, version, frozen_by))
    except PackageUnreadable as e:
        raise ApiError(409, "version_incomplete", f"This version cannot be given whole: {e}") from e
    _record(
        db,
        connection,
        found,
        "task_set.version_downloaded",
        actor,
        at,
        version=version.number,
        tasks=len(items),
        bytes=len(held_bytes),
    )
    return held_bytes
