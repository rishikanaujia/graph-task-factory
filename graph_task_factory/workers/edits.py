"""The job that checks a person's edit of a task (docs/product/R3.md).

Given an edit's id, it claims the edit and then:

1. reads the package of the revision the edit started from, for the outline
   the task was drawn from;
2. opens the graph the edit names and the connection's database, and has the
   engine decide the edit: the nine hard checks, in their order;
3. writes how it ended. A refused edit changes nothing and keeps the check's
   sentence. A passed one is packaged, **the package is written to disk, and
   only then** does the task's record say it has a new revision.

An edit is decided once and is not carried on: a job that dies leaves a record
that is read as "did not finish" after a while, and the person submits the
edit again. A package written for an edit that then made no revision, because
the task changed meanwhile, is removed.

Nothing of the edit but its question reaches the solver's model. The models
come from this service's environment; which ones is said by the edit's record.
"""

from __future__ import annotations

import logging
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import task_edits
from graph_task_factory.dal.models import Connection, Task, TaskEdit
from graph_task_factory.engine import edit as editing
from graph_task_factory.engine.config import ModelSettings
from graph_task_factory.engine.connectors import Connector, connect
from graph_task_factory.engine.errors import ConnectorError, GraphError, LLMError
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm.base import LLMClient, Role
from graph_task_factory.engine.llm.roles import client_for
from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.engine.stages.outline import Outline
from graph_task_factory.utils import task_package
from graph_task_factory.utils.addresses import Resolver
from graph_task_factory.workers import stores
from graph_task_factory.workers.connecting import CannotConnect, connection_settings
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.spending import Spending

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


class _Failed(Exception):
    """The edit could not be decided: no check refused it. `outcome` is one of `dal.task_edits`' words."""

    def __init__(self, outcome: str, reason: str) -> None:
        super().__init__(reason)
        self.outcome, self.reason = outcome, reason


@dataclass(frozen=True)
class EditClients:
    """The models an edit is checked with: the solver, and the describer for an advisory note."""

    solver: LLMClient
    describer: LLMClient | None = None


def clients_of(settings: ModelSettings, edit: TaskEdit) -> EditClients:
    """The clients for an edit: the models it was started with, reached at this installation's addresses.

    Only the two roles an edit uses are set up. Raises `LLMError` when one
    cannot be; no other model is used in its place.
    """
    named = edit.asked.get("models") or {}
    wanted = {role: chosen for role, chosen in named.items() if role in (Role.SOLVER.value, Role.DESCRIBER.value)}
    chosen = settings.with_roles(wanted) if wanted else settings
    solver, describer = chosen.for_role(Role.SOLVER), chosen.for_role(Role.DESCRIBER)
    made = client_for(solver, chosen)
    return EditClients(made, made if describer == solver else client_for(describer, chosen))


def _checks(outcome: editing.EditOutcome) -> list[dict[str, Any]]:
    return [c.model_dump(mode="json") for c in outcome.checks]


def _decide(
    sessions: sessionmaker[Session],
    edit: TaskEdit,
    task: Task,
    connection: Connection,
    settings: WorkerSettings,
    clients: EditClients,
    open_connector: Callable[[ConnectionSettings], Connector],
    resolve: Resolver | None,
    now: Callable[[], datetime],
) -> bool:
    """Check the edit and write how it ended. Raises `_Failed` when it could not be decided."""
    with sessions() as db:
        started_from = task_edits.revision(db, task.id, edit.from_revision)
        refused_before, refused_by_solvers = task_edits.refused_since_last_revision(db, task.id)
    folder = stores.package_at(settings.data_dir, started_from.package) if started_from is not None else None
    try:
        if folder is None:
            raise task_package.PackageError("its record does not say where its package is")
        before = task_package.read(folder)
    except task_package.PackageError:
        # What the package's error says may quote the package.
        said = f"The package of revision {edit.from_revision}, which this edit starts from, cannot be read."
        raise _Failed(task_edits.COULD_NOT_BE_CHECKED, said) from None
    outline = Outline.model_validate(before.outline) if before.outline else None

    path = stores.existing_store(settings.data_dir, connection.id, edit.build_id)
    if not path.is_dir():
        said = "The graph this edit was to be checked against is no longer kept. Submit the edit again."
        raise _Failed(task_edits.COULD_NOT_BE_CHECKED, said)
    try:
        source_settings = connection_settings(connection, settings, resolve)
    except CannotConnect as e:
        raise _Failed(task_edits.COULD_NOT_BE_CHECKED, e.detail) from None

    asked = editing.Edit(title=edit.title, question=edit.question, sql=edit.sql)
    options = editing.EditOptions(hide_personal_names=bool(edit.asked.get("hide_personal_names", False)))
    with GraphStore.open(path) as store, open_connector(source_settings) as connector:
        source = store.source()
        if source["id"] != str(connection.id):
            # The edit would be checked against a database the graph was not built from.
            raise _Failed(task_edits.COULD_NOT_BE_CHECKED, "The graph was not built from this connection.")
        outcome = editing.check(asked, outline, store, connector, clients.solver, clients.describer, options)
        if not outcome.accepted:
            found = {"outcome": outcome.status, "failed_check": outcome.failed_check, "reason": outcome.reason}
            with sessions() as db:
                written = task_edits.refuse(db, edit, now(), checks=_checks(outcome), **found)
                db.commit()
            return written
        info = editing.EditInfo(
            package_id=f"{task.id}-edit-{edit.id}",
            edited_from=before.id,
            source=source,
            solver=f"{clients.solver.provider} {clients.solver.model}",
            solver_shown=options.solver_kind.value,
            refused_before=refused_before,
            refused_by_solvers=refused_by_solvers,
            origin="revalidated" if edit.kind == "revalidation" else "edited",
        )
        package = editing.package(outcome, info, store)

    # On disk first: a revision whose package is not there would be a task that cannot be read.
    task_package.write(stores.package_path(settings.data_dir, connection.id, edit.id, task.id), package)
    with sessions() as db:
        made = task_edits.accept(
            db,
            edit,
            now(),
            package=stores.package_location(connection.id, edit.id, task.id),
            result_hash=task_package.result_hash(package.columns, package.rows),
            snapshot=package.snapshot,
            shape=package.shape,
            difficulty=str(package.facets.get("difficulty", task_package.NOT_MEASURED)),
            tables=[t.name for t in package.tables],
            left_outline=outcome.left_outline,
            checks=_checks(outcome),
        )
        db.commit()
    if made is None:
        # The task changed meanwhile, or the edit is no longer this job's: no record names the package.
        stores.remove_package(settings.data_dir, connection.id, edit.id, task.id)
        return False
    return True


def check_edit(
    session_factory: sessionmaker[Session],
    edit_id: uuid.UUID,
    settings: WorkerSettings,
    clients: EditClients | Callable[[TaskEdit], EditClients],
    *,
    open_connector: Callable[[ConnectionSettings], Connector] = connect,
    resolve: Resolver | None = None,
    now: Callable[[], datetime] = _now,
) -> bool:
    """Check one edit. True when how it ended was written by this job; False when it was not this job's,
    or the task had changed.

    `open_connector`, `resolve` and `now` are replaced in tests.
    """
    with session_factory() as db:
        edit = task_edits.claim(db, edit_id, now())
        task = db.get(Task, edit.task_id) if edit is not None else None
        connection = db.get(Connection, task.connection_id) if task is not None else None
        db.commit()
    if edit is None or task is None or connection is None:
        log.info("edit %s: not there to take", edit_id)
        return False
    try:
        if callable(clients):
            try:
                clients = clients(edit)
            except LLMError as e:
                # The engine's own sentence, which names the setting that is missing and never its value.
                said = f"This runner's models could not be set up: {e}."
                raise _Failed(task_edits.COULD_NOT_BE_CHECKED, said) from None
        spending = Spending(
            session_factory,
            [clients.solver, clients.describer],
            workspace_id=connection.workspace_id,
            connection_id=connection.id,
            kind="edit",
            record_id=edit.id,
            currency=settings.currency,
            now=now,
        )
        try:
            written = _decide(session_factory, edit, task, connection, settings, clients, open_connector, resolve, now)
        finally:
            # An edit is one task and runs to its end; what it asked is counted however it ended, and a
            # count that cannot be written does not undo a revision already made.
            spending.count_quietly()
        log.info("edit %s: decided%s", edit_id, "" if written else " (made no revision)")
        return written
    except _Failed as e:
        outcome, reason = e.outcome, e.reason
    except stores.NoDataDirectory as e:
        outcome, reason = task_edits.COULD_NOT_BE_CHECKED, f"This runner has nowhere to read graphs or keep tasks: {e}."
    except (ConnectorError, GraphError) as e:
        outcome, reason = task_edits.COULD_NOT_BE_CHECKED, str(e)
    except Exception as e:
        # Where it happened is logged; the exception's own text, which may quote a value, is not.
        where = "".join(traceback.format_tb(e.__traceback__))
        log.error("edit %s failed unexpectedly: %s\n%s", edit_id, type(e).__name__, where)
        outcome = task_edits.UNEXPECTED
        reason = "The check failed in a way that was not expected. The details are in the runner's log."
    with session_factory() as db:
        written = task_edits.fail(db, edit, now(), outcome, reason)
        db.commit()
    log.info("edit %s: failed (%s)%s", edit_id, outcome, "" if written else " (no longer this job's)")
    return written
