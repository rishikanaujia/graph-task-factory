"""Adding, changing, testing and deleting a workspace's connections (docs/platform/P2.md).

What holds here:

- **A password is sealed the moment it arrives** and exists afterwards only
  sealed. Nothing in this module can open one: the API has no private key.
  Without a key for sealing, nothing is saved (SEC-2).
- **An address is checked before it is saved** (SEC-3). The worker checks it
  again before it connects.
- **Changing where a connection goes, or who it signs in as, needs the password
  again** (APP-3). Otherwise a member could point a saved connection at a server
  of their own and have the stored password sent to it.
- **Every change adds its audit entry in the same transaction** (SEC-6). An
  entry names fields that changed and never a password.
- **A test is a record first.** It is committed as queued, then the job is
  sent; a job that cannot be sent marks the test failed at once.

A refusal is a `Refused` with a sentence for the person who filled in the form.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, scopes
from graph_task_factory.dal import connection_tests as tests
from graph_task_factory.dal.models import (
    DATABASE_TYPES,
    Catalogue,
    Connection,
    ConnectionTest,
    GraphBuild,
    Scope,
    User,
    Workspace,
)
from graph_task_factory.server import audit
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.jobs import Jobs, JobsUnavailable
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils import sealing
from graph_task_factory.utils.addresses import AddressRefused, checked_addresses
from graph_task_factory.utils.jobs import BUILD_GRAPH, REMOVE_STORES, TEST_CONNECTION

log = logging.getLogger(__name__)

# Longest name, database, schema or account. Generous: PostgreSQL's own limit for a name is 63 bytes, MySQL's 64.
MAX_NAME = 128
# The same limit as for a person's own password (docs/platform/P1.md).
MAX_PASSWORD = 1024
# A change to any of these means the tables on offer may be different ones.
_ELSEWHERE = ("host", "port", "database", "schema_name", "account")
# The most unknown names repeated back in a refusal.
_NAMED = 5
# A change to any of these needs the password again.
_NEEDS_PASSWORD = ("host", "port", "account", "encrypted")
_FIELDS = ("name", "host", "port", "database", "schema_name", "account", "encrypted")


class Refused(ApiError):
    """A change that was refused, with the reason for the person who asked."""


def _invalid(message: str) -> Refused:
    return Refused(422, "invalid_connection", message)


def _text(value: str, what: str, *, required: bool = True) -> str:
    """A field as it is stored: trimmed, of a sensible length, and holding no control character."""
    value = value.strip()
    if required and not value:
        raise _invalid(f"{what} is needed.")
    if len(value) > MAX_NAME:
        raise _invalid(f"{what} can be at most {MAX_NAME} characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise _invalid(f"{what} holds a character that cannot be used.")
    return value


def _password(value: str) -> str:
    if not value:
        raise _invalid("The password is needed.")
    if len(value) > MAX_PASSWORD:
        raise _invalid(f"The password can be at most {MAX_PASSWORD:,} characters.")
    return value


def _address(settings: Settings, host: str, port: int) -> None:
    try:
        checked_addresses(host, port, settings.allowed_hosts)
    except AddressRefused as e:
        raise Refused(422, e.kind.value, f"{e}.") from e


def _seal(settings: Settings, connection_id: uuid.UUID, password: str) -> tuple[bytes, str]:
    try:
        key = settings.secrets_public_key
        return sealing.seal(key, str(connection_id), password), sealing.fingerprint(key)
    except sealing.SecretError as e:
        log.error("a connection's password could not be sealed: %s", e)
        raise Refused(
            503,
            "secrets_not_configured",
            "Passwords cannot be stored yet: this installation has no key for sealing them. "
            "The person who runs it can make one with gtf-admin new-secret-key.",
        ) from e


def _schema(type_: str, schema_name: str) -> str:
    schema_name = _text(schema_name, "The schema", required=False)
    if schema_name and type_ != "postgresql":
        raise _invalid("Only a PostgreSQL connection has a schema.")
    return schema_name


def _save(db: Db, name: str, apply: Callable[[], None]) -> None:
    """Make a change and flush it, turning the database's refusal of a repeated name into a sentence.

    The change is made inside the savepoint: opening one flushes whatever is
    already pending, and a refusal there would undo the whole transaction
    instead of this one change.
    """
    try:
        with db.begin_nested():
            apply()
            db.flush()
    except IntegrityError as e:
        if "uq_connections_workspace_id" not in str(e.orig):
            raise
        raise Refused(409, "name_taken", f"This workspace already has a connection named {name}.") from e


def latest_tests(db: Db, connection_ids: list[uuid.UUID]) -> dict[uuid.UUID, ConnectionTest]:
    """Each connection's most recent test, in one query."""
    if not connection_ids:
        return {}
    newest_first = func.row_number().over(
        partition_by=ConnectionTest.connection_id, order_by=(ConnectionTest.requested_at.desc(), ConnectionTest.id)
    )
    ranked = (
        select(ConnectionTest.id, newest_first.label("place"))
        .where(ConnectionTest.connection_id.in_(connection_ids))
        .subquery()
    )
    rows = db.scalars(select(ConnectionTest).join(ranked, ranked.c.id == ConnectionTest.id).where(ranked.c.place == 1))
    return {t.connection_id: t for t in rows}


def create(
    db: Db,
    settings: Settings,
    *,
    workspace_id: uuid.UUID,
    actor: User,
    at: datetime,
    name: str,
    type: str,  # noqa: A002  (the field's name in the API and the table)
    host: str,
    port: int,
    database: str,
    schema_name: str,
    account: str,
    password: str,
    encrypted: bool,
) -> Connection:
    """Add a connection with its password sealed. Does not commit and does not test it."""
    if type not in DATABASE_TYPES:
        raise _invalid(f"The type must be one of: {', '.join(DATABASE_TYPES)}.")
    # Counted under a lock on the workspace, so that two added at once cannot both be the last allowed.
    db.execute(select(Workspace.id).where(Workspace.id == workspace_id).with_for_update())
    held = db.scalar(select(func.count()).select_from(Connection).where(Connection.workspace_id == workspace_id))
    if (held or 0) >= settings.max_connections_per_workspace:
        raise ApiError(
            409,
            "too_many_connections",
            f"This workspace has {held} connections, which is the most it may have. "
            "Delete one it no longer needs before adding another.",
        )
    name = _text(name, "The name")
    host = _text(host, "The host")
    _address(settings, host, port)
    connection = Connection(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        name=name,
        type=type,
        host=host,
        port=port,
        database=_text(database, "The database"),
        schema_name=_schema(type, schema_name),
        account=_text(account, "The account"),
        encrypted=encrypted,
        created_by=actor.id,
        created_at=at,
        changed_at=at,
    )
    connection.sealed_password, connection.key_fingerprint = _seal(settings, connection.id, _password(password))
    _save(db, name, lambda: db.add(connection))
    audit.record(
        db,
        at=at,
        actor=actor,
        action="connection.added",
        workspace_id=workspace_id,
        target=name,
        details={"id": str(connection.id), "type": type, "host": host, "port": port, "database": connection.database},
    )
    return connection


def change(
    db: Db,
    settings: Settings,
    connection: Connection,
    *,
    actor: User,
    at: datetime,
    password: str | None = None,
    **wanted: str | int | bool | None,
) -> tuple[list[str], bool]:
    """Change the fields given. Returns the names of those that changed and whether the password was replaced.

    Does not commit. Nothing is written, and no audit entry added, when nothing differs.
    """
    new: dict[str, str | int | bool] = {}
    for field in _FIELDS:
        value = wanted.get(field)
        if value is None:
            continue
        if field in ("name", "host", "database", "account"):
            value = _text(str(value), f"The {field}")
        elif field == "schema_name":
            value = _schema(connection.type, str(value))
        if value != getattr(connection, field):
            new[field] = value
    if password is not None:
        password = _password(password)
    if password is None and any(f in new for f in _NEEDS_PASSWORD):
        raise Refused(
            422,
            "password_needed",
            "Changing the host, the port, the account or the encryption needs the connection's password entered again.",
        )
    if not new and password is None:
        return [], False
    if "host" in new or "port" in new:
        _address(settings, str(new.get("host", connection.host)), int(new.get("port", connection.port)))
    sealed = _seal(settings, connection.id, password) if password is not None else None

    def apply() -> None:
        for field, value in new.items():
            setattr(connection, field, value)
        if sealed is not None:
            connection.sealed_password, connection.key_fingerprint = sealed
        connection.changed_at = at

    _save(db, str(new.get("name", connection.name)), apply)
    if any(f in new for f in _ELSEWHERE):
        # What was read from the old place says nothing about the new one. The scope
        # is kept: its names are checked against the next catalogue when it is shown.
        scopes.forget_catalogue(db, connection.id)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="connection.changed",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"id": str(connection.id), "changed": sorted(new), "password_replaced": password is not None},
    )
    return sorted(new), password is not None


def remove(db: Db, settings: Settings, connection: Connection, *, actor: User, at: datetime) -> None:
    """Delete a connection: its sealed password, its tests, its scope and its builds. Does not commit.

    Its graph is files on disk, which only a builder can remove. A row is
    written saying they are to go, in the same transaction as the delete, and
    `send_removal` is called after the commit. Refused while a build is under
    way, which would be writing to the folder being removed.
    """
    under_way = builds.latest(db, [connection.id]).get(connection.id)
    if under_way is not None and builds.unfinished(under_way, at, settings.build_patience):
        raise Refused(409, "build_under_way", "This connection's graph is being built. Cancel the build first.")
    audit.record(
        db,
        at=at,
        actor=actor,
        action="connection.deleted",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={
            "id": str(connection.id),
            "type": connection.type,
            "host": connection.host,
            "port": connection.port,
            "database": connection.database,
            "account": connection.account,
        },
    )
    builds.request_removal(db, connection.id, at)
    db.delete(connection)


def send_removal(jobs: Jobs, connection_id: uuid.UUID) -> None:
    """Tell the builder there are files to remove. If it cannot be told now, it finds the record when it next starts
    or builds, so nothing is done about a failure here."""
    try:
        jobs.send(REMOVE_STORES, str(connection_id))
    except JobsUnavailable:
        log.warning(
            "the removal of connection %s's graph files could not be sent; the builder will find it", connection_id
        )


def start_test(db: Db, settings: Settings, connection: Connection, *, actor: User, at: datetime) -> ConnectionTest:
    """Add a queued test and its audit entry. Does not commit; `send_test` is called after the commit."""
    try:
        test = tests.start(db, connection.id, actor.id, at, settings.patience)
    except tests.AlreadyTesting as e:
        raise Refused(409, "already_testing", "This connection is being tested. Wait for that to finish.") from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="connection.tested",
        workspace_id=connection.workspace_id,
        target=connection.name,
        # Who made the product connect, and where.
        details={"id": str(connection.id), "host": connection.host, "port": connection.port},
    )
    return test


def send_test(db: Db, jobs: Jobs, test: ConnectionTest, at: datetime) -> bool:
    """Hand a committed test to the workers. If that cannot be done, mark it failed, commit, and return False."""
    try:
        jobs.send(TEST_CONNECTION, str(test.id))
        return True
    except JobsUnavailable:
        tests.fail_unstarted(
            db, test, at, tests.COULD_NOT_BE_QUEUED, "The test could not be started: the job queue is not answering."
        )
        db.commit()
        db.refresh(test)
        return False


def set_scope(db: Db, connection: Connection, names: list[str], *, actor: User, at: datetime) -> None:
    """Choose the connection's tables and views. Does not commit.

    The audit entry says how many were chosen, not which: table names are a
    customer's, and the scope's own record holds them.
    """
    try:
        scope = scopes.set_scope(db, connection.id, names, actor.id, at)
    except scopes.NothingOnOffer as e:
        raise Refused(
            409,
            "nothing_on_offer",
            "This connection's tables have not been read yet. Test it, and choose once the test has passed.",
        ) from e
    except scopes.UnknownTables as e:
        shown = ", ".join(e.names[:_NAMED]) + (f" and {len(e.names) - _NAMED} more" if len(e.names) > _NAMED else "")
        raise Refused(422, "unknown_tables", f"Not among this connection's tables and views: {shown}.") from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="connection.scope_set",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"id": str(connection.id), "tables": len(scope.tables)},
    )


def start_build(db: Db, settings: Settings, connection: Connection, *, actor: User, at: datetime) -> GraphBuild:
    """Add a queued build of the connection's scope, and its audit entry. Does not commit.

    Refused when there is nothing to build, when the scope names a table the
    connection no longer offers, when the connection's latest test did not
    pass, and while another build is under way.
    """
    scope = db.get(Scope, connection.id)
    if scope is None or not scope.tables:
        raise Refused(409, "empty_scope", "Choose the tables and views to use before building the graph.")
    missing = scopes.missing_from(db.get(Catalogue, connection.id), scope.tables)
    if missing:
        raise Refused(
            409,
            "scope_out_of_date",
            f"{len(missing)} of the chosen tables and views are no longer among those the connection offers. "
            "Test the connection and save the scope again.",
        )
    test = latest_tests(db, [connection.id]).get(connection.id)
    if test is None or tests.as_read(test, at, settings.patience)[0] != "succeeded":
        raise Refused(409, "not_tested", "The connection's latest test did not pass. Test it again before building.")
    try:
        build = builds.start(db, connection.id, scope.tables, actor.id, at, settings.build_patience)
    except builds.AlreadyBuilding as e:
        raise Refused(409, "already_building", "This connection's graph is already being built.") from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="connection.build_started",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"id": str(connection.id), "build": str(build.id), "tables": len(build.scope)},
    )
    return build


def send_build(db: Db, jobs: Jobs, build: GraphBuild, at: datetime) -> bool:
    """Hand a committed build to the builder. If that cannot be done, mark it failed, commit, and return False."""
    try:
        jobs.send(BUILD_GRAPH, str(build.id))
        return True
    except JobsUnavailable:
        builds.fail_unstarted(
            db, build, at, builds.COULD_NOT_BE_QUEUED, "The build could not be started: the job queue is not answering."
        )
        db.commit()
        db.refresh(build)
        return False


def cancel_build(db: Db, connection: Connection, build: GraphBuild, *, actor: User, at: datetime) -> None:
    """Ask for a build to stop, with its audit entry. Does not commit. Nothing happens to one that has ended."""
    if build.status not in ("queued", "running"):
        return
    builds.cancel(db, build, at)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="connection.build_cancelled",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"id": str(connection.id), "build": str(build.id)},
    )
