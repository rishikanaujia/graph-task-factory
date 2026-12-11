"""Editing a task in the application: when an edit may be submitted, submitting, withdrawing, restoring,
and laying two revisions side by side (docs/product/R3.md).

What an edit is and how it lives is in `dal/task_edits.py`; the runner checks
it. Here is what a person may ask for and what each asking records.

**An edit is checked only against a graph that is what the workspace
decided,** by the rule a run and an evaluation start by (`server/runs.py`,
`graph_not_as_decided`): the checks read the scope, the trusted joins and the
marked columns from the graph.

**An edit names its graph and its models when it is submitted.** The runner
uses exactly those. A workspace that keeps everything on the installation is
not got round by an edit.

An audit entry says how long a title, a question and SQL were, never what they
said: they may quote the database.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, task_edits, workspace_settings
from graph_task_factory.dal.models import Connection, GraphBuild, Task, TaskEdit, TaskRevision, User
from graph_task_factory.server import audit, model_settings
from graph_task_factory.server import cost as cost_rules
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.jobs import Jobs, JobsUnavailable
from graph_task_factory.server.runs import graph_not_as_decided
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils.jobs import CHECK_EDIT
from graph_task_factory.utils.package_view import PackageView
from graph_task_factory.utils.personal_data import PersonalDataSettings

# The two roles an edit's check uses: the solver for solver agreement, the describer for an advisory note.
EDIT_ROLES = ("solver", "describer")


@dataclass(frozen=True)
class Readiness:
    """Whether an edit of a task may be submitted now."""

    # Empty when one may be. Otherwise one word and a sentence saying what to do.
    code: str = ""
    reason: str = ""
    graph: GraphBuild | None = None
    models: model_settings.Models | None = None
    personal: PersonalDataSettings | None = None
    # The task's edit that is waiting or being checked, when that is why.
    under_way: TaskEdit | None = None

    @property
    def ready(self) -> bool:
        return not self.code


def readiness(db: Db, settings: Settings, connection: Connection, task: Task, at: datetime) -> Readiness:
    """Why an edit of this task may not be submitted now, or that it may. Reads only."""
    graph = builds.current(db, [connection.id]).get(connection.id)
    models = model_settings.models(db, connection.workspace_id)
    personal = workspace_settings.personal_data(db, connection.workspace_id)
    found: dict[str, Any] = {"graph": graph, "models": models, "personal": personal}
    under_way = task_edits.unfinished(db, task.id, at, settings.edit_patience)
    if under_way is not None:
        said = "An edit of this task is waiting or being checked. Wait for it, or withdraw it while it waits."
        return Readiness("already_editing", said, under_way=under_way, **found)
    solver = models.roles.get("solver")
    if solver is None or not solver.model:
        return Readiness(
            "no_runner",
            "No service that asks models has started on this installation, so an edit cannot be checked: "
            "its last check asks a solver's model.",
            **found,
        )
    stale = graph_not_as_decided(db, connection, graph, personal)
    if stale is not None:
        return Readiness(*stale, **found)
    if models.settings.local_only:
        leaving = [r for r in EDIT_ROLES if r in models.roles and models.roles[r].model and not models.roles[r].local]
        if leaving:
            return Readiness(
                "models_not_local",
                "This workspace keeps everything on this installation, and the "
                f"{' and the '.join(leaving)} would use a model that does not.",
                **found,
            )
    # Last: the workspace's monthly limit. An edit's check asks the solver's model, and the describer's.
    asked = [{"provider": r.provider, "model": r.model} for name, r in models.roles.items() if name in EDIT_ROLES]
    over = cost_rules.stops(db, settings, connection.workspace_id, at, asked)
    if over is not None:
        return Readiness(*over, **found)
    return Readiness(**found)


def _lengths(title: str, question: str, sql: str) -> dict[str, int]:
    return {"title_characters": len(title), "question_characters": len(question), "sql_characters": len(sql)}


def submit(
    db: Db,
    settings: Settings,
    connection: Connection,
    task: Task,
    current: PackageView | None,
    asked: dict[str, Any],
    *,
    actor: User,
    at: datetime,
) -> TaskEdit:
    """Add a queued edit and its audit entry. Does not commit. Refused, with the reason, when one may not be
    submitted or changes nothing.

    `asked` has `revision`, `title`, `question` and `sql`. `current` is the
    package of the task's current revision, or None when it cannot be read: an
    edit then has nothing to start from.
    """
    ready = readiness(db, settings, connection, task, at)
    if not ready.ready or ready.graph is None or ready.models is None or ready.personal is None:
        raise ApiError(409, ready.code, ready.reason)
    if current is None:
        raise ApiError(409, "package_unreadable", "This task's package cannot be read, so there is nothing to edit.")
    title, question, sql = (asked[name].strip() for name in ("title", "question", "sql"))
    same = (current.title.strip(), current.question.strip(), current.sql.strip()) == (title, question, sql)
    if asked["revision"] == task.current_revision and same:
        raise ApiError(422, "nothing_changed", "This is the task as it stands: nothing was changed.")
    models = {
        role: {"provider": chosen.provider, "model": chosen.model}
        for role, chosen in ready.models.roles.items()
        if role in EDIT_ROLES and chosen.model
    }
    # Fixed now: the runner checks with exactly these, whatever the settings become meanwhile.
    started_with = {"models": models, "hide_personal_names": ready.personal.hide_names}
    try:
        edit = task_edits.start(
            db,
            task,
            asked["revision"],
            title,
            question,
            sql,
            actor.id,
            at,
            settings.edit_patience,
            build_id=ready.graph.id,
            asked=started_with,
        )
    except task_edits.InvalidEdit as e:
        raise ApiError(422, "invalid_edit", str(e)) from e
    except task_edits.AlreadyEditing as e:
        raise ApiError(409, "already_editing", "An edit of this task is waiting or being checked.") from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="task.edit_submitted",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={
            "task": str(task.id),
            "edit": str(edit.id),
            "from_revision": edit.from_revision,
            "models": {role: f"{m['provider']} {m['model']}" for role, m in sorted(models.items())},
        }
        | _lengths(title, question, sql),
    )
    return edit


def revalidate(
    db: Db,
    settings: Settings,
    connection: Connection,
    task: Task,
    current: PackageView | None,
    stale: bool,
    *,
    actor: User,
    at: datetime,
) -> TaskEdit:
    """Add a queued re-validation of a stale task and its audit entry. Does not commit (docs/product/R5.md).

    A re-validation is an edit that changes nothing: the task's own title,
    question and SQL go through the nine checks on the data as it is now, and
    what passes is its next revision, with the result the SQL returns now.
    Offered only for a task known to be stale: one that still answers has
    nothing to re-validate. Refused for the reasons an edit is.
    """
    if not stale:
        raise ApiError(
            409, "not_stale", "Only a task whose reference SQL no longer returns its result is re-validated."
        )
    ready = readiness(db, settings, connection, task, at)
    if not ready.ready or ready.graph is None or ready.models is None or ready.personal is None:
        raise ApiError(409, ready.code, ready.reason)
    if current is None:
        raise ApiError(409, "package_unreadable", "This task's package cannot be read, so it cannot be re-validated.")
    models = {
        role: {"provider": chosen.provider, "model": chosen.model}
        for role, chosen in ready.models.roles.items()
        if role in EDIT_ROLES and chosen.model
    }
    try:
        edit = task_edits.start(
            db,
            task,
            task.current_revision,
            current.title,
            current.question,
            current.sql,
            actor.id,
            at,
            settings.edit_patience,
            build_id=ready.graph.id,
            asked={"models": models, "hide_personal_names": ready.personal.hide_names},
            kind="revalidation",
        )
    except task_edits.InvalidEdit as e:
        raise ApiError(422, "invalid_edit", str(e)) from e
    except task_edits.AlreadyEditing as e:
        raise ApiError(409, "already_editing", "An edit of this task is waiting or being checked.") from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="task.revalidation_submitted",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={
            "task": str(task.id),
            "edit": str(edit.id),
            "from_revision": edit.from_revision,
            "models": {role: f"{m['provider']} {m['model']}" for role, m in sorted(models.items())},
        },
    )
    return edit


def send(db: Db, jobs: Jobs, edit: TaskEdit, at: datetime) -> bool:
    """Hand a committed edit to the runner. If that cannot be done, mark it failed, commit, and return False."""
    try:
        jobs.send(CHECK_EDIT, str(edit.id))
        return True
    except JobsUnavailable:
        said = "The edit could not be checked: the job queue is not answering. Submit it again."
        task_edits.fail_unstarted(db, edit, at, task_edits.COULD_NOT_BE_QUEUED, said)
        db.commit()
        db.refresh(edit)
        return False


def withdraw(db: Db, connection: Connection, task: Task, edit: TaskEdit, *, actor: User, at: datetime) -> None:
    """Take back an edit that is still waiting for the runner, with its audit entry. Does not commit.

    Refused for one the runner has taken up or that is decided.
    """
    if not task_edits.withdraw(db, edit, at):
        raise ApiError(409, "not_waiting", "Only an edit that is still waiting to be checked can be withdrawn.")
    audit.record(
        db,
        at=at,
        actor=actor,
        action="task.edit_withdrawn",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"task": str(task.id), "edit": str(edit.id)},
    )


def restore(
    db: Db, settings: Settings, connection: Connection, task: Task, number: int, *, actor: User, at: datetime
) -> TaskRevision:
    """Make an earlier revision the task as it stands, with its audit entry. Does not commit."""
    was = task.current_revision
    try:
        restored = task_edits.restore(db, task.id, number, actor.id, at, settings.edit_patience)
    except task_edits.InvalidRestore as e:
        raise ApiError(409, "cannot_restore", str(e)) from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="task.revision_restored",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"task": str(task.id), "revision": number, "was": was},
    )
    return restored


@dataclass(frozen=True)
class Line:
    """One line of two texts laid side by side: in both, or only in the first ("a") or the second ("b")."""

    side: str
    text: str


def lines(a: str, b: str) -> list[Line]:
    """Two texts line by line, in order, each line marked as in both or in one of them.

    Lines are matched whole. `difflib.ndiff` also looked for the most similar pair among lines that differ,
    which took longer by a cube of their number: two texts of a few hundred lines that differ throughout
    took minutes, and a viewer could ask for it again and again.
    """
    left, right = a.strip().splitlines(), b.strip().splitlines()
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if tag == "equal":
            out.extend(Line("both", text) for text in left[i1:i2])
            continue
        out.extend(Line("a", text) for text in left[i1:i2])
        out.extend(Line("b", text) for text in right[j1:j2])
    return out


@dataclass(frozen=True)
class Compared:
    """What differs between two revisions' packages. None for what cannot be said: a package could not be read."""

    title: bool | None = None
    question: bool | None = None
    sql: bool | None = None
    tables: bool | None = None
    outline: bool | None = None
    # Whether the two expected results are the same, by their recorded hashes.
    same_result: bool | None = None
    sql_lines: tuple[Line, ...] = ()


def compare(a: TaskRevision, b: TaskRevision, first: PackageView | None, second: PackageView | None) -> Compared:
    """Two revisions side by side. Their results are compared by the hash each revision recorded."""
    hashed = a.result_hash is not None and b.result_hash is not None
    same_result = (a.result_hash == b.result_hash) if hashed else None
    if first is None or second is None:
        return Compared(same_result=same_result)
    return Compared(
        title=first.title != second.title,
        question=first.question.strip() != second.question.strip(),
        sql=first.sql.strip() != second.sql.strip(),
        tables=sorted(t.name for t in first.tables) != sorted(t.name for t in second.tables),
        outline=(first.outline is None) != (second.outline is None),
        same_result=same_result,
        sql_lines=tuple(lines(first.sql, second.sql)),
    )
