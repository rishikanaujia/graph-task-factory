"""The platform database's tables (docs/TDD.md, section 6.1).

Slice P1: people, sessions, workspaces, the audit log. Slice P2: connections and their tests.
Slice P3: what a connection offers, what was chosen from it, and the builds of its graph.
Slice P4: what people decided about a graph, their notes, and a workspace's personal-data settings.
Slice P5: runs and the tasks they decide, and the models the installation's runner is set to use.
Slice P6: accepted tasks as records of their own, their revisions, and people's reviews of them.
Slice P7: invitations to a workspace, what each provider offers, and a workspace's choice of models.
Slice R1: task sets, the working lists that frozen versions are made from, and their versions.
Slice R2: evaluations of a frozen version. Slice R3: a person's edits of a task, and which revision was current when.
Slice R5: checks of whether tasks still return their results, and how each task's data stands.
Slice R6: what model work used and cost, the prices it is costed at, and a workspace's monthly limit.

Ids are UUIDs made by the application, so that nothing in a URL or a path on
disk comes from a name a person typed. Times are stored with their zone.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

ROLES = ("owner", "editor", "viewer")
# The database types the application offers. The engine also reads SQLite files;
# the application must not, because a path typed by a user would be read on the
# worker's disk. A test in the workers keeps this list inside the engine's.
DATABASE_TYPES = ("mysql", "postgresql")
TEST_STATUSES = ("queued", "running", "succeeded", "failed")
BUILD_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
RUN_STATUSES = ("queued", "running", "finished", "failed", "cancelled")
# How a task of a run can stand: not yet decided, or one of the engine's five outcomes, in its words.
# A review's decision. A revision with no review is waiting; that is not stored.
REVIEW_DECISIONS = ("approved", "rejected")
# How an edit of a task can stand: waiting for the runner, being checked, or decided one of three ways.
EDIT_STATUSES = ("queued", "checking", "passed", "refused", "failed")
# Why a revision became the task as it stands.
CURRENT_REASONS = ("generated", "edited", "restored", "revalidated")
# What an edit is: a person's change, or the same task put through the checks again on the data as it is now.
EDIT_KINDS = ("edit", "revalidation")
# How a check of a connection's tasks can stand, and how one task's data can.
DATA_CHECK_STATUSES = ("queued", "running", "finished", "failed")
DATA_STANDINGS = ("answers", "stale", "not_checked")
# The kinds of work that ask a model, as a usage line names them.
USAGE_KINDS = ("run", "evaluation", "edit")
TASK_STATUSES = ("pending", "accepted", "ambiguous", "unsolved", "rejected by the checks", "not written")

# Names for constraints, so a migration can name the one it changes.
_NAMES = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=_NAMES)


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _time(**options: Any) -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), **options)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _id()
    # Stored trimmed and in lower case; compared that way.
    email: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _time()


class Session(Base):
    """One sign-in. Only a hash of its token is here."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = _time()
    last_used_at: Mapped[datetime] = _time()
    expires_at: Mapped[datetime] = _time()
    address: Mapped[str] = mapped_column(Text, default="")
    user_agent: Mapped[str] = mapped_column(Text, default="")


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _time()


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (CheckConstraint("role IN ('owner', 'editor', 'viewer')", name="role"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _time()


class SignInAttempt(Base):
    """Every attempt to sign in that was checked against a password, for counting failures (ACC-5)."""

    __tablename__ = "sign_in_attempts"
    __table_args__ = (
        Index("ix_sign_in_attempts_email_at", "email", "at"),
        Index("ix_sign_in_attempts_address_at", "address", "at"),
    )

    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(Text)
    address: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = _time()
    succeeded: Mapped[bool] = mapped_column(Boolean)


class AuditEntry(Base):
    """Who did what (SEC-6). The database refuses to change or remove a row: see the first migration.

    The workspace and the person are kept as plain ids, not foreign keys, and
    the person's email address is copied in, so that an entry still says who
    and where after either has been deleted.
    """

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_workspace_at", "workspace_id", "at"),)

    id: Mapped[uuid.UUID] = _id()
    at: Mapped[datetime] = _time()
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # An email address, or how the change was made when no signed-in person made it ("admin command").
    actor: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    target: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Connection(Base):
    """A database a workspace has added. Its password is here only sealed (see `utils/sealing.py`)."""

    __tablename__ = "connections"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name"),
        CheckConstraint("type IN ('mysql', 'postgresql')", name="type"),
    )

    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    host: Mapped[str] = mapped_column(Text)
    port: Mapped[int] = mapped_column(Integer)
    database: Mapped[str] = mapped_column(Text)
    # PostgreSQL only: the schema to read. Empty means the database's default.
    schema_name: Mapped[str] = mapped_column(Text, default="")
    account: Mapped[str] = mapped_column(Text)
    # Whether the connection to the database must be encrypted.
    encrypted: Mapped[bool] = mapped_column(Boolean, default=True)
    sealed_password: Mapped[bytes] = mapped_column(LargeBinary)
    # Which public key sealed it, so that a later change of key can find what it still has to seal again.
    key_fingerprint: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = _time()
    changed_at: Mapped[datetime] = _time()


class ConnectionTest(Base):
    """One test of a connection: asked for by a person, carried out by a worker.

    A connection has at most one test that is queued or running; the database
    refuses a second. A finished test is never changed: the earlier ones are
    the connection's history. Read a test's state through
    `dal.connection_tests.as_read`, which knows when an unfinished one has been
    waiting too long to still be believed.
    """

    __tablename__ = "connection_tests"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
        Index("ix_connection_tests_connection_requested", "connection_id", "requested_at"),
        Index(
            "uq_connection_tests_one_unfinished",
            "connection_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(Text, default="queued")
    requested_at: Mapped[datetime] = _time()
    claimed_at: Mapped[datetime | None] = _time(nullable=True)
    finished_at: Mapped[datetime | None] = _time(nullable=True)
    # How it ended, as one word: the engine's outcome, or one of this platform's own (`dal.connection_tests`).
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    # One sentence for a person. Never holds the password: the engine removes it from what a driver says.
    detail: Mapped[str] = mapped_column(Text, default="")
    tables: Mapped[int | None] = mapped_column(Integer, nullable=True)
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # None means it could not be told; `write_reason` says why.
    can_write: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    write_reason: Mapped[str] = mapped_column(Text, default="")
    # Whether the connection that was made was encrypted, as the database reported it.
    was_encrypted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    server_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    seconds: Mapped[float | None] = mapped_column(Float, nullable=True)


class Catalogue(Base):
    """The tables and views a connection's account could read, as its latest successful test found them.

    One row for a connection, replaced by each successful test. Names and
    counts from a customer's database; no value of any column. A scope is
    chosen from it.
    """

    __tablename__ = "connection_catalogues"

    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True)
    read_at: Mapped[datetime] = _time()
    # A list of {name, is_view, columns, rows, rows_exact}, by name.
    tables: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # True when the database had more than were kept (`dal.scopes.MAX_LISTED`).
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)


class Scope(Base):
    """The tables and views of a connection that the workspace uses. One for a connection."""

    __tablename__ = "scopes"

    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True)
    # Names, sorted. Each was in the catalogue when the scope was saved.
    tables: Mapped[list[str]] = mapped_column(JSONB)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_at: Mapped[datetime] = _time()


class GraphBuild(Base):
    """One build of a connection's graph: asked for by a person, carried out by the builder.

    A connection has at most one build that is queued or running; the database
    refuses a second. The connection's graph is its latest build that
    succeeded: a build becomes that, and replaces the one before, in the one
    transaction that marks it succeeded. Read a build's state through
    `dal.builds.as_read`, which knows when a running one has gone silent.
    """

    __tablename__ = "graph_builds"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="status"),
        Index("ix_graph_builds_connection_requested", "connection_id", "requested_at"),
        Index(
            "uq_graph_builds_one_unfinished",
            "connection_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(Text, default="queued")
    # The scope as it was when the build was asked for: a copy, so that the
    # record still says what was built after the scope has changed.
    scope: Mapped[list[str]] = mapped_column(JSONB)
    # Where the build has got to: the engine's stage, and steps done of steps in it (0 of 0 for a stage with none).
    stage: Mapped[str] = mapped_column(Text, default="")
    done: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    requested_at: Mapped[datetime] = _time()
    claimed_at: Mapped[datetime | None] = _time(nullable=True)
    # When the builder last said it was still at work. A running build not heard from for a while is read as failed.
    heard_at: Mapped[datetime | None] = _time(nullable=True)
    finished_at: Mapped[datetime | None] = _time(nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    # For a build that did not succeed: why, as one word, and a sentence for a person.
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    # For one that did: the snapshot's id and what the engine reported (counts, roles, caps reached, timings).
    snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # What people had decided when the build was taken up, which is what it applied (`dal.decisions.snapshot`).
    # Compared with the decisions as they are now to say how many are not yet in the graph.
    decisions: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class StoreRemoval(Base):
    """A deleted connection whose graph files are still to be removed from disk.

    The connection's row is gone, so its id is kept here without a foreign key:
    it is the name of the folder to remove. The row goes once the folder has.
    """

    __tablename__ = "store_removals"

    connection_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    requested_at: Mapped[datetime] = _time()


class JoinDecision(Base):
    """What a person decided about a join between two columns of a connection: confirmed, rejected, or added.

    One row for a pair of columns, whichever way round the join runs; the two
    columns are kept in sorted order so that a pair has one row. Withdrawing a
    decision removes the row.
    """

    __tablename__ = "join_decisions"
    __table_args__ = (CheckConstraint("decision IN ('confirmed', 'rejected', 'added')", name="decision"),)

    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True)
    a_table: Mapped[str] = mapped_column(Text, primary_key=True)
    a_column: Mapped[str] = mapped_column(Text, primary_key=True)
    b_table: Mapped[str] = mapped_column(Text, primary_key=True)
    b_column: Mapped[str] = mapped_column(Text, primary_key=True)
    decision: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime] = _time()


class ColumnDecision(Base):
    """What a person decided about a column: excluded, included (not personal data), or marked (personal data)."""

    __tablename__ = "column_decisions"
    __table_args__ = (CheckConstraint("decision IN ('excluded', 'included', 'marked')", name="decision"),)

    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True)
    table_name: Mapped[str] = mapped_column(Text, primary_key=True)
    column_name: Mapped[str] = mapped_column(Text, primary_key=True)
    decision: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime] = _time()


class DescriptionDecision(Base):
    """What a person decided about a code column of a table and the column the graph links as saying what its codes
    mean: rejected. Withdrawing the decision removes the row (docs/product/R17.md)."""

    __tablename__ = "description_decisions"
    __table_args__ = (CheckConstraint("decision IN ('rejected')", name="decision"),)

    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True)
    table_name: Mapped[str] = mapped_column(Text, primary_key=True)
    code_column: Mapped[str] = mapped_column(Text, primary_key=True)
    description_column: Mapped[str] = mapped_column(Text, primary_key=True)
    decision: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime] = _time()


class GraphNote(Base):
    """What a person wrote about a table, or about one of its columns. One note for each."""

    __tablename__ = "graph_notes"

    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True)
    table_name: Mapped[str] = mapped_column(Text, primary_key=True)
    # Empty for a note on the table itself.
    column_name: Mapped[str] = mapped_column(Text, primary_key=True, default="")
    text: Mapped[str] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # The author's email address, copied in so the note still says who wrote it after they are gone.
    author: Mapped[str] = mapped_column(Text, default="")
    changed_at: Mapped[datetime] = _time()


class WorkspaceSettings(Base):
    """What a workspace's owner chose. A workspace with no row has the defaults (`utils/personal_data.py`).

    So far: how personal data is recognised and handled (APP-9). Generation
    defaults and model settings join it in slice P7.
    """

    __tablename__ = "workspace_settings"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    detect_personal_data: Mapped[bool] = mapped_column(Boolean)
    # The words in a column's name that mark it: a list of lower-case words.
    personal_data_words: Mapped[list[str]] = mapped_column(JSONB)
    personal_data_by_values: Mapped[bool] = mapped_column(Boolean)
    hide_personal_data_names: Mapped[bool] = mapped_column(Boolean)
    personal_data_join_keys: Mapped[bool] = mapped_column(Boolean)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_at: Mapped[datetime] = _time()


class Run(Base):
    """One run: tasks generated from a connection's graph and checked against its database.

    A record first, as a build is. A connection has at most one run that is
    queued or running. A run is stored as it goes: its proposals when they are
    selected (`run_tasks`), each task when it is decided. One that stops being
    heard from is interrupted, not lost: it can be claimed again and carries on
    from what is stored (`dal.runs`).
    """

    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'finished', 'failed', 'cancelled', 'stopped')", name="status"),
        Index("ix_runs_connection_requested", "connection_id", "requested_at"),
        Index(
            "uq_runs_one_unfinished",
            "connection_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"))
    # The build whose graph the run reads. Kept as an id: the build's row may go while the run's record stays.
    build_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(Text, default="queued")
    # "proposing" until the proposals are stored, then "working".
    stage: Mapped[str] = mapped_column(Text, default="proposing")
    # What was asked for: count, shapes, max_joins, repairs; max_filters when given (docs/product/R17.md).
    asked: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The same seed, graph and options draw the same outlines, so a run that carries on draws what it drew.
    seed: Mapped[int] = mapped_column(Integer)
    # Each role's provider and model as the runner used them (MOD-8). Empty until the run is taken up.
    models: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # What proposing found: outlines drawn, duplicates dropped, and each outline the designer refused, with why.
    found: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    requested_at: Mapped[datetime] = _time()
    claimed_at: Mapped[datetime | None] = _time(nullable=True)
    heard_at: Mapped[datetime | None] = _time(nullable=True)
    finished_at: Mapped[datetime | None] = _time(nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    # Why it ended early or failed, as a sentence for a person. Empty for a run that went to its end.
    stopped: Mapped[str] = mapped_column(Text, default="")


class RunTask(Base):
    """One proposal of a run, and how the task made from it ended.

    Written as `pending` when the run's proposals are selected, and filled in
    once when the task is decided. What is here is what the run's page shows:
    the question, the SQL and the sentence each check gave. Result rows are in
    the task's package and nowhere else (SEC-5).
    """

    __tablename__ = "run_tasks"
    __table_args__ = (
        UniqueConstraint("run_id", "place"),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'ambiguous', 'unsolved', 'rejected by the checks', 'not written')",
            name="status",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    # Its place in the run, from 1.
    place: Mapped[int] = mapped_column(Integer)
    # The proposal as the engine's own data: an outline, a title and an intent. Read back to carry a run on.
    proposal: Mapped[dict[str, Any]] = mapped_column(JSONB)
    title: Mapped[str] = mapped_column(Text)
    shape: Mapped[str] = mapped_column(Text)
    difficulty: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending")
    question: Mapped[str] = mapped_column(Text, default="")
    # The check that refused the last attempt, and its sentence. Empty for an accepted task.
    failed_check: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    # Every attempt: the question, the SQL, the author's error if it gave no answer, and each check's sentence.
    attempts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Advisory notes on an accepted task. Reported; they decided nothing.
    advisory: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Where an accepted task's package is, under the data directory. Made of ids.
    package: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = _time(nullable=True)


class ModelRole(Base):
    """The provider and model one role uses, as the installation's runner reported when it started.

    The API may not read the runner's environment or import the engine, and has
    to say which models a run will use before it starts. Names only: never an
    address or a key.
    """

    __tablename__ = "model_roles"

    role: Mapped[str] = mapped_column(Text, primary_key=True)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    # Whether its prompts stay on this installation's machine (a local model) or go to the gateway.
    local: Mapped[bool] = mapped_column(Boolean)
    reported_at: Mapped[datetime] = _time()


class Task(Base):
    """An accepted task: what a run's checks accepted, as a thing of its own that people read and review.

    Made in the same write that marks its run's row accepted, so there is never
    one without the other. Only accepted tasks have one. What it holds is for
    listing and finding; the question, the SQL and the result are in its
    revision's package.
    """

    __tablename__ = "tasks"
    __table_args__ = (Index("ix_tasks_connection_created", "connection_id", "created_at"),)

    id: Mapped[uuid.UUID] = _id()
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"))
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    # The run's row it was accepted as. One task for each.
    run_task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("run_tasks.id", ondelete="CASCADE"), unique=True)
    title: Mapped[str] = mapped_column(Text)
    shape: Mapped[str] = mapped_column(Text)
    difficulty: Mapped[str] = mapped_column(Text)
    # The names of the tables its reference SQL reads.
    tables: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # The number of the revision that is the task as it stands. The title, shape, difficulty and tables
    # above are that revision's, copied here for listing; `dal.task_edits` moves them together.
    current_revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _time()


class TaskRevision(Base):
    """One revision of a task: a package that passed the checks. Numbered from 1; never changed once written.

    The first is what a run's checks accepted. Each later one is a person's
    edit that passed the same checks (docs/product/R3.md). A revision holds
    what a list shows of it, so that making an earlier one current again needs
    no package to be read.
    """

    __tablename__ = "task_revisions"
    __table_args__ = (UniqueConstraint("task_id", "number"),)

    id: Mapped[uuid.UUID] = _id()
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    # Where its package is, under the data directory. Made of ids.
    package: Mapped[str] = mapped_column(Text)
    # The hash of its expected result, as its package records it. None where that was not recorded.
    result_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The snapshot of the graph it was validated on.
    snapshot: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _time()
    title: Mapped[str] = mapped_column(Text)
    # "not measured" for both when a person's SQL left the task's outline.
    shape: Mapped[str] = mapped_column(Text)
    difficulty: Mapped[str] = mapped_column(Text)
    tables: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # The edit it came from. None for a generated revision.
    edit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("task_edits.id", ondelete="SET NULL"), nullable=True)
    # Who made it. None for a generated revision, and when the person is gone.
    made_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # Edits of the task the checks refused between the revision before this one and this one, and how many
    # of those solver agreement refused. Kept so that a reviewer can see a question reworded until it passed.
    refused_before: Mapped[int] = mapped_column(Integer, default=0)
    refused_by_solvers: Mapped[int] = mapped_column(Integer, default=0)
    # Whether the edit's SQL left the outline the task was drawn from.
    left_outline: Mapped[bool] = mapped_column(Boolean, default=False)


class TaskEdit(Base):
    """What a person asked a task to become: a title, a question and SQL, starting from one revision.

    A record first, as a run is. The runner checks it with the nine hard
    checks; one that passes becomes the task's next revision, and one that is
    refused changes nothing and is kept, with the check that refused it. A
    task has at most one edit that is queued or being checked. What is here is
    what the task's page shows; no result row is kept.
    """

    __tablename__ = "task_edits"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'checking', 'passed', 'refused', 'failed')", name="status"),
        CheckConstraint("kind IN ('edit', 'revalidation')", name="kind"),
        Index("ix_task_edits_task_requested", "task_id", "requested_at"),
        Index(
            "uq_task_edits_one_unfinished",
            "task_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'checking')"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    # The number of the revision the person started from: the task's current one when the edit was asked for.
    from_revision: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    question: Mapped[str] = mapped_column(Text)
    sql: Mapped[str] = mapped_column(Text)
    # "edit", or "revalidation": the same title, question and SQL, checked again because the data moved.
    kind: Mapped[str] = mapped_column(Text, default="edit")
    # The build whose graph the checks read. Kept as an id: the build's row may go while the edit's record stays.
    build_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # What the check was started with: {"models": {"solver": {...}, "describer": {...}}, "hide_personal_names": ...}.
    # The edit is checked with these models and no others.
    asked: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(Text, default="queued")
    requested_at: Mapped[datetime] = _time()
    claimed_at: Mapped[datetime | None] = _time(nullable=True)
    finished_at: Mapped[datetime | None] = _time(nullable=True)
    # How it ended, as one word. For a refused edit, a run's words: "rejected by the checks", "ambiguous",
    # "unsolved". For a failed one, why no check decided it (`dal.task_edits`).
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The check that refused it, and one sentence for a person: that check's, or why the edit failed.
    failed_check: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    # Each check that ran: its name, whether it passed, its sentence. Never a check's data, which can hold rows.
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # What each solver run wrote and how it ended, when solver agreement was reached: the model, its SQL, the
    # outcome. Never its rows.
    solver_runs: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # The number of the revision it became. None unless it passed.
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TaskCurrent(Base):
    """Which revision of a task became the task as it stands, when, by whom and why. Added to, never changed."""

    __tablename__ = "task_current"
    __table_args__ = (
        CheckConstraint("why IN ('generated', 'edited', 'restored', 'revalidated')", name="why"),
        Index("ix_task_current_task_at", "task_id", "at"),
    )

    id: Mapped[uuid.UUID] = _id()
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    # The number of the revision that became current, and the one that was current before it (none for the first).
    revision: Mapped[int] = mapped_column(Integer)
    was: Mapped[int | None] = mapped_column(Integer, nullable=True)
    why: Mapped[str] = mapped_column(Text)
    by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    at: Mapped[datetime] = _time()


class TaskReview(Base):
    """A person's decision on one revision of a task. The latest is the revision's standing; all are kept.

    Review never changes whether a task is valid: that was decided by running
    queries. It records whether a person who knows the database would use it.
    """

    __tablename__ = "task_reviews"
    __table_args__ = (
        CheckConstraint("decision IN ('approved', 'rejected')", name="decision"),
        Index("ix_task_reviews_revision_number", "revision_id", "number"),
        UniqueConstraint("revision_id", "number"),
    )

    id: Mapped[uuid.UUID] = _id()
    revision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_revisions.id", ondelete="CASCADE"))
    # Its place among the revision's reviews, from 1. The highest is the latest.
    number: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(Text)
    # For a rejection: which of the fixed reasons (`dal.tasks.REJECTION_REASONS`). Empty for an approval.
    reason: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[datetime] = _time()


class Invitation(Base):
    """An owner's invitation of an email address to a workspace, with a role (ACC-4).

    The link an owner is given holds a token; only its hash is here, as for a
    session, so that reading this table gives nobody a way in. An invitation is
    used once, ends at a set time, and can be withdrawn. A workspace has at
    most one for an address that is neither used nor withdrawn.
    """

    __tablename__ = "invitations"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'editor', 'viewer')", name="role"),
        Index(
            "uq_invitations_one_open",
            "workspace_id",
            "email",
            unique=True,
            postgresql_where=text("used_at IS NULL AND withdrawn_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    # The address it is for, as addresses are kept: trimmed and lower-case. Only that address can accept it.
    email: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = _time()
    expires_at: Mapped[datetime] = _time()
    used_at: Mapped[datetime | None] = _time(nullable=True)
    withdrawn_at: Mapped[datetime | None] = _time(nullable=True)


class EmailLink(Base):
    """A request for a link by email: to sign up, or to reset a password (docs/product/R16.md).

    The API records the request and nothing more, the same for every address.
    The worker decides what to send: a link, a note that an account exists, or
    nothing; it makes the link's token, keeps only its hash here, and puts the
    token in the mail and nowhere else. A link is used once, ends at a set
    time, and is replaced by a later one for the same address and purpose.
    """

    __tablename__ = "email_links"
    __table_args__ = (
        CheckConstraint("kind IN ('sign_up', 'reset')", name="kind"),
        CheckConstraint("outcome IS NULL OR outcome IN ('link', 'notice', 'nothing')", name="outcome"),
        Index("ix_email_links_email_created_at", "email", "created_at"),
        Index("ix_email_links_address_created_at", "address", "created_at"),
    )

    id: Mapped[uuid.UUID] = _id()
    kind: Mapped[str] = mapped_column(Text)
    # As addresses are kept: trimmed and lower-case.
    email: Mapped[str] = mapped_column(Text)
    # The name a person signing up gave. Empty for a reset.
    name: Mapped[str] = mapped_column(Text, default="")
    # The caller's address it was asked from, as failed sign-ins count it.
    address: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _time()
    expires_at: Mapped[datetime] = _time()
    # Set once, by the worker that takes the request up: a request is decided once.
    claimed_at: Mapped[datetime | None] = _time(nullable=True)
    # What the worker decided to send. None until it has decided.
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Only with a link. Unique, so that a token names one request.
    token_hash: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    sent_at: Mapped[datetime | None] = _time(nullable=True)
    failed_at: Mapped[datetime | None] = _time(nullable=True)
    # Why it was not sent: a kind of failure, or the limit. Never the mail server's words.
    failure: Mapped[str] = mapped_column(Text, default="")
    used_at: Mapped[datetime | None] = _time(nullable=True)
    # When a later link for the same address and purpose took its place.
    replaced_at: Mapped[datetime | None] = _time(nullable=True)


class ModelOffer(Base):
    """What one provider offers, as the installation's runner last listed it: model names, or why none.

    A workspace chooses each role's model from these. Names only: the
    provider's address and key stay in the runner's environment.
    """

    __tablename__ = "model_offers"

    # "litellm" (the gateway) or "ollama" (the local server).
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    # Whether prompts sent to it stay on this installation's machine.
    local: Mapped[bool] = mapped_column(Boolean)
    models: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # Why its models are not known, when they are not. A sentence with no address and no key.
    problem: Mapped[str] = mapped_column(Text, default="")
    reported_at: Mapped[datetime] = _time()


class WorkspaceRunSettings(Base):
    """What a workspace's owner chose about runs: which model does each role, whether everything stays local,
    and what a run starts with.

    A workspace with no row uses the installation's models and has no such
    rule. Kept apart from the personal-data settings: they are changed apart,
    and a row of either can exist without the other.
    """

    __tablename__ = "workspace_run_settings"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    # role -> {"provider": ..., "model": ...}, for the roles the workspace chose.
    # A role not here uses the installation's.
    role_models: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Every role must use the local provider, or a run is refused.
    local_only: Mapped[bool] = mapped_column(Boolean, default=False)
    # What the start form begins with: count, shapes, max_joins, repairs. Only what the workspace set;
    # what it did not set begins as the installation has it.
    run_defaults: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_at: Mapped[datetime] = _time()


class TaskSet(Base):
    """A working list of approved tasks of one connection, from which frozen versions are made (SET-1).

    Tasks are added and removed freely. Nothing is measured on a set: an
    evaluation is given a frozen version of one.
    """

    __tablename__ = "task_sets"
    __table_args__ = (UniqueConstraint("connection_id", "name"),)

    id: Mapped[uuid.UUID] = _id()
    # Every task of a set comes from this connection's database: a version is answered on one database.
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    # What the set is for, in its maker's words.
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = _time()
    changed_at: Mapped[datetime] = _time()


class TaskSetItem(Base):
    """A task in a set as it is being worked on."""

    __tablename__ = "task_set_items"

    set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_sets.id", ondelete="CASCADE"), primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True, index=True)
    # Its place in the list: tasks stay in the order they were added, and a version is frozen in that order.
    # Places are not closed up when a task is taken out; only their order means anything.
    place: Mapped[int] = mapped_column(Integer)
    added_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    added_at: Mapped[datetime] = _time()


class TaskSetVersion(Base):
    """A task set as it stood when it was frozen: a list of tasks that never changes (SET-2).

    Numbered 1, 2, 3 within its set. Written once: a trigger refuses to update
    a version or any of its tasks (see the migration). They go only with their
    connection.
    """

    __tablename__ = "task_set_versions"
    __table_args__ = (UniqueConstraint("set_id", "number"),)

    id: Mapped[uuid.UUID] = _id()
    set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_sets.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    # The set's name when it was frozen: the set can be renamed afterwards, and the version says what it was.
    set_name: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="")
    # A hash over its tasks in order: each task's id, revision and content hash. Two copies of a version
    # with the same fingerprint hold the same tasks: the same questions, reference SQL and expected results.
    fingerprint: Mapped[str] = mapped_column(Text)
    task_count: Mapped[int] = mapped_column(Integer)
    frozen_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    frozen_at: Mapped[datetime] = _time()


class TaskSetVersionItem(Base):
    """One task of a frozen version: which revision, and hashes of what that revision's package held.

    A version points at revisions and does not copy packages. A revision is
    never changed once written; downloading a version checks each package
    against the hash kept here.
    """

    __tablename__ = "task_set_version_items"

    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task_set_versions.id", ondelete="CASCADE"), primary_key=True
    )
    place: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    revision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_revisions.id", ondelete="CASCADE"))
    revision_number: Mapped[int] = mapped_column(Integer)
    result_hash: Mapped[str] = mapped_column(Text)
    # A hash of the task's question, reference SQL and expected result together, as its package had them.
    # What the package is checked against when the version is given: any of the three altered is found.
    content_hash: Mapped[str] = mapped_column(Text)
    # As they were when it was frozen.
    title: Mapped[str] = mapped_column(Text)
    shape: Mapped[str] = mapped_column(Text)
    difficulty: Mapped[str] = mapped_column(Text)
    # Whether the tables the task reads were as its package recorded them, as far as the graph knew then:
    # unchanged, changed, or not_known.
    data_state: Mapped[str] = mapped_column(Text, default="not_known")


class Evaluation(Base):
    """A frozen version given to solvers (SET-3): a record first, stored as it goes, as a run is.

    Each solver is a way of showing the database and a model. For each task of
    the version and each solver there is one attempt. A connection has at most
    one evaluation that is queued or running; one that stops being heard from
    is interrupted, not lost, and carries on from what is stored
    (`dal.evaluations`).
    """

    __tablename__ = "evaluations"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'finished', 'failed', 'cancelled', 'stopped')", name="status"),
        CheckConstraint("stage IN ('checking', 'working')", name="stage"),
        Index("ix_evaluations_connection_requested", "connection_id", "requested_at"),
        Index(
            "uq_evaluations_one_unfinished",
            "connection_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"))
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_set_versions.id", ondelete="CASCADE"), index=True)
    # The build whose graph the solvers are shown. Kept as an id: the build's row may go while this stays.
    build_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(Text, default="queued")
    # "checking" until every package has been checked against the version and its tasks are stored; then "working".
    stage: Mapped[str] = mapped_column(Text, default="checking")
    # The solvers, in order: each {"show": ..., "provider": ..., "model": ...}. A solver is known by its
    # place in this list, from 0. The evaluation uses these models and no others.
    solvers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    requested_at: Mapped[datetime] = _time()
    claimed_at: Mapped[datetime | None] = _time(nullable=True)
    heard_at: Mapped[datetime | None] = _time(nullable=True)
    finished_at: Mapped[datetime | None] = _time(nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    # Why it ended early or failed, as a sentence for a person. Empty for one that went to its end.
    stopped: Mapped[str] = mapped_column(Text, default="")


class EvaluationTask(Base):
    """One task of the version in one evaluation: whether it could be judged.

    Written as `pending` when the evaluation's packages have been checked, and
    decided once: `judged` when its reference SQL still returned its recorded
    result, `not_judged` with the reason when it did not or could not be run.
    A task not judged is left out of every figure. Which task it is is the
    version's item at the same place.
    """

    __tablename__ = "evaluation_tasks"
    __table_args__ = (CheckConstraint("status IN ('pending', 'judged', 'not_judged')", name="status"),)

    evaluation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"), primary_key=True)
    place: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(Text, default="pending")
    # Why it was not judged. Empty otherwise.
    reason: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[datetime | None] = _time(nullable=True)


class EvaluationAttempt(Base):
    """One solver's one attempt at one task. Written once, when it is decided.

    What is kept is what the page shows: whether it solved the task, the
    outcome in words, the SQL the model wrote, and the tables it was shown. The
    rows its SQL returned are compared and not kept.
    """

    __tablename__ = "evaluation_attempts"

    evaluation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"), primary_key=True)
    place: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The solver's place in the evaluation's list, from 0.
    solver: Mapped[int] = mapped_column(Integer, primary_key=True)
    solved: Mapped[bool] = mapped_column(Boolean)
    outcome: Mapped[str] = mapped_column(Text)
    sql: Mapped[str] = mapped_column(Text, default="")
    shown: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # Whether every table the reference reads was among those shown. Null when that is not known.
    covered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # The provider and model that wrote the SQL, as the runner used them (MOD-8).
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    decided_at: Mapped[datetime] = _time()


class DataCheck(Base):
    """One check of whether a connection's tasks still return their results (docs/product/R5.md).

    A record first, stored as it goes. Asked for by a person, or made by
    itself after a build of the connection's graph. A connection has at most
    one that is queued or running. One that stops being heard from did not
    finish; what it had checked is kept (`dal.data_checks`).
    """

    __tablename__ = "data_checks"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'finished', 'failed')", name="status"),
        CheckConstraint("origin IN ('person', 'build')", name="origin"),
        Index("ix_data_checks_connection_requested", "connection_id", "requested_at"),
        Index(
            "uq_data_checks_one_unfinished",
            "connection_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"))
    # Who asked. None for a check that followed a build, and when the person is gone.
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # "person", or "build": it followed the build named, by itself.
    origin: Mapped[str] = mapped_column(Text, default="person")
    build_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # The one task to check. None for all of the connection's tasks.
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True)
    status: Mapped[str] = mapped_column(Text, default="queued")
    # How many tasks it set out to check. None until it is taken up.
    tasks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requested_at: Mapped[datetime] = _time()
    claimed_at: Mapped[datetime | None] = _time(nullable=True)
    heard_at: Mapped[datetime | None] = _time(nullable=True)
    finished_at: Mapped[datetime | None] = _time(nullable=True)
    # Why it failed, as a sentence for a person. Empty for one that went to its end.
    stopped: Mapped[str] = mapped_column(Text, default="")


class TaskDataCheck(Base):
    """What one check found of one revision of a task. Written once; every one is kept.

    A revision's standing is its latest. `answers`: its reference SQL returned
    its recorded result. `stale`: it returned something else, or can no longer
    be run. `not_checked`: nothing was learned, and `reason` says why. No row
    of any result is here.
    """

    __tablename__ = "task_data_checks"
    __table_args__ = (
        CheckConstraint("standing IN ('answers', 'stale', 'not_checked')", name="standing"),
        UniqueConstraint("check_id", "revision_id"),
        Index("ix_task_data_checks_revision_checked", "revision_id", "checked_at"),
    )

    id: Mapped[uuid.UUID] = _id()
    check_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("data_checks.id", ondelete="CASCADE"), index=True)
    revision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_revisions.id", ondelete="CASCADE"))
    standing: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, default="")
    # The tables it reads that had changed since it was validated: [{"table": ..., "how": ...}]. Names only.
    changed: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    checked_at: Mapped[datetime] = _time()


class UsageLine(Base):
    """What one stretch of model work used, and what it cost (docs/product/R6.md). Added, never changed or
    removed: the database refuses both.

    One line for each provider and model asked while a task of a run, a task
    of an evaluation, or an edit was decided. The workspace and the connection
    are kept as ids with no link: what was spent was spent, whatever becomes
    of either.
    """

    __tablename__ = "usage_lines"
    __table_args__ = (
        CheckConstraint("kind IN ('run', 'evaluation', 'edit')", name="kind"),
        Index("ix_usage_lines_workspace_at", "workspace_id", "at"),
        Index("ix_usage_lines_record", "kind", "record_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    connection_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # What the work was, and the id of the run, the evaluation or the edit.
    kind: Mapped[str] = mapped_column(Text)
    record_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    requests: Mapped[int] = mapped_column(Integer)
    # Tokens sent and received, as the provider reported them.
    prompt_tokens: Mapped[int] = mapped_column(Integer)
    completion_tokens: Mapped[int] = mapped_column(Integer)
    # Requests that came back with no token count: their tokens are in neither total, nor in the cost.
    unreported: Mapped[int] = mapped_column(Integer, default=0)
    # The price it was costed at, for a million tokens sent and received. None when no price was set.
    price_sent: Mapped[Any | None] = mapped_column(Numeric(18, 6), nullable=True)
    price_received: Mapped[Any | None] = mapped_column(Numeric(18, 6), nullable=True)
    # What it cost. None when no price was set for the model: not known, never zero.
    cost: Mapped[Any | None] = mapped_column(Numeric(18, 6), nullable=True)
    at: Mapped[datetime] = _time()


class ModelPrice(Base):
    """What a provider's model costs from a moment on, for a million tokens sent and a million received.

    Set for the whole installation by whoever runs it. Added, never changed: a
    new price is a new row, and the one in force is the latest that has begun.
    """

    __tablename__ = "model_prices"
    __table_args__ = (
        CheckConstraint("sent >= 0 AND received >= 0", name="not_negative"),
        Index("ix_model_prices_model_from", "provider", "model", "from_at"),
    )

    id: Mapped[uuid.UUID] = _id()
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    sent: Mapped[Any] = mapped_column(Numeric(18, 6))
    received: Mapped[Any] = mapped_column(Numeric(18, 6))
    from_at: Mapped[datetime] = _time()
    # Who set it, as the audit log names them.
    set_by: Mapped[str] = mapped_column(Text)


class WorkspaceCostSettings(Base):
    """A workspace's monthly limit on what model work may cost. A workspace with no row, or no amount, has none."""

    __tablename__ = "workspace_cost_settings"
    __table_args__ = (
        CheckConstraint("monthly_limit IS NULL OR monthly_limit >= 0", name="not_negative"),
        # With a ceiling there is always a limit, and it is no higher (docs/product/R15.md).
        CheckConstraint(
            "ceiling IS NULL OR (monthly_limit IS NOT NULL AND monthly_limit <= ceiling)", name="under_the_ceiling"
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    monthly_limit: Mapped[Any | None] = mapped_column(Numeric(18, 6), nullable=True)
    # The highest the limit may be set by an owner; set only by whoever runs the installation. None: no ceiling.
    ceiling: Mapped[Any | None] = mapped_column(Numeric(18, 6), nullable=True)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_at: Mapped[datetime] = _time()
