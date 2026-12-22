"""What the API returns. Each is built field by field from stored data; none has a field for a secret."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from graph_task_factory.dal import builds, runs
from graph_task_factory.dal.builds import BuildPatience
from graph_task_factory.dal.connection_tests import Patience, as_read
from graph_task_factory.dal.models import Connection, ConnectionTest, User
from graph_task_factory.dal.models import GraphBuild as BuildRecord
from graph_task_factory.dal.models import Run as RunRecord
from graph_task_factory.dal.models import RunTask as RunTaskRecord
from graph_task_factory.dal.runs import RunPatience
from graph_task_factory.utils.graph_view import (
    ColumnView,
    DescribesView,
    JoinView,
    SearchResult,
    TableSummary,
    ValuePage,
)
from graph_task_factory.utils.package_view import PackageView

# The longest text any request field may hold. A bound, not a rule: each field is checked where it is used.
_FIELD = 2000


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Account(_Out):
    id: uuid.UUID
    email: str
    name: str

    @classmethod
    def of(cls, user: User) -> Account:
        return cls(id=user.id, email=user.email, name=user.name)


class WorkspaceSummary(_Out):
    id: uuid.UUID
    name: str
    # The caller's role in it: owner, editor or viewer.
    role: str


class Me(_Out):
    user: Account
    workspaces: list[WorkspaceSummary]


class WorkspaceDetail(WorkspaceSummary):
    created_at: datetime


class SignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1)


class SignedIn(_Out):
    user: Account


class SignInOptions(_Out):
    """What the sign-in page offers on this installation (docs/product/R15.md, R16.md). No address, no secret."""

    # "Try the demo": a press signs in as the demo account.
    demo: bool
    # Signing up by a link sent by email.
    sign_up: bool
    # Choosing a new password by a link sent by email.
    reset: bool


class SignUpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=1, max_length=320)
    name: str = Field(min_length=1, max_length=200)


class ForgotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=1, max_length=320)


class LinkAsked(_Out):
    """The one answer to asking for a link, whatever the address: it says nothing about whether it has an
    account."""

    message: str


class LinkLookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(max_length=_FIELD)


class LinkFor(_Out):
    """What a link is for, for the page that opens it."""

    # sign_up or reset.
    kind: str
    email: str
    expires_at: datetime


class LinkUseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(max_length=_FIELD)
    password: str = Field(min_length=1)


class LinkUsed(_Out):
    user: Account
    # The workspace a sign-up made, to open next; None for a reset.
    workspace_id: uuid.UUID | None


class Health(_Out):
    status: str
    # Whether a key for sealing connection passwords is set, and whether the job queue answers.
    sealing_ready: bool
    queue_ready: bool


class ConnectionTestOut(_Out):
    """One test of a connection, as it should be shown now."""

    id: uuid.UUID
    # queued, running, succeeded or failed. One that waited too long is shown as failed.
    status: str
    # How it ended, as one word, once it has.
    outcome: str | None
    detail: str
    requested_at: datetime
    finished_at: datetime | None
    tables: int | None
    views: int | None
    # None: it could not be told, and `write_reason` says why.
    can_write: bool | None
    write_reason: str
    was_encrypted: bool | None
    server_version: str | None
    seconds: float | None

    @classmethod
    def of(cls, test: ConnectionTest, now: datetime, patience: Patience) -> ConnectionTestOut:
        status, outcome, detail = as_read(test, now, patience)
        return cls(
            id=test.id,
            status=status,
            outcome=outcome,
            detail=detail,
            requested_at=test.requested_at,
            finished_at=test.finished_at,
            tables=test.tables,
            views=test.views,
            can_write=test.can_write,
            write_reason=test.write_reason,
            was_encrypted=test.was_encrypted,
            server_version=test.server_version,
            seconds=test.seconds,
        )


class BuildReportOut(_Out):
    """What a finished build put in the graph, as the engine reported it. Every figure was counted, none estimated."""

    tables: int
    columns: int
    declared_joins: int
    # Distinct value texts indexed, and how many columns hold indexed values.
    values: int
    indexed_columns: int
    # Each column role with how many columns have it, and each reason a column was not indexed.
    roles: dict[str, int]
    not_indexed: dict[str, int]
    personal_by_name: int
    personal_by_values: int
    # Columns a person marked as personal data, which the rules had not.
    personal_by_person: int
    joins_inferred: int
    # Inferred joins strong enough to make tasks from.
    joins_trusted: int
    joins_by_evidence: dict[str, int]
    # Columns with more distinct values than the cap for one column.
    columns_truncated: int
    tables_sampled: list[str]
    tables_without_checksum: int
    # Every limit that stopped the build doing more, in words.
    caps_reached: list[str]
    queries: int
    seconds: float
    disk_bytes: int

    @classmethod
    def of(cls, report: dict[str, Any]) -> BuildReportOut:
        counts = report.get("counts") or {}
        seconds = sum(float(report.get(k) or 0) for k in ("read_seconds", "write_seconds", "join_seconds"))
        return cls(
            tables=int(counts.get("tables", 0)),
            columns=int(counts.get("columns", 0)),
            declared_joins=int(counts.get("declared_joins", 0)),
            values=int(counts.get("values", 0)),
            indexed_columns=int(counts.get("indexed_columns", 0)),
            roles={str(k): int(v) for k, v in (report.get("roles") or {}).items()},
            not_indexed={str(k): int(v) for k, v in (report.get("not_indexed") or {}).items()},
            personal_by_name=int(report.get("personal_by_name", 0)),
            personal_by_values=int(report.get("personal_by_values", 0)),
            personal_by_person=int(report.get("personal_by_person", 0)),
            joins_inferred=int(report.get("joins_inferred", 0)),
            joins_trusted=int(report.get("joins_trusted", 0)),
            joins_by_evidence={str(k): int(v) for k, v in (report.get("joins_by_evidence") or {}).items()},
            columns_truncated=int(report.get("columns_truncated", 0)),
            tables_sampled=[str(t) for t in report.get("tables_sampled") or []],
            tables_without_checksum=len(report.get("tables_without_checksum") or []),
            caps_reached=[str(c) for c in report.get("caps_reached") or []],
            queries=int(report.get("queries", 0)),
            seconds=round(seconds, 1),
            disk_bytes=int(report.get("disk_bytes", 0)),
        )


class BuildOut(_Out):
    """One build of a connection's graph, as it should be shown now."""

    id: uuid.UUID
    # queued, running, succeeded, failed or cancelled. A running build that has gone silent is shown as failed.
    status: str
    # While running: the stage, and steps done of the steps in it (0 of 0 for a stage with none).
    stage: str
    done: int
    total: int
    # How many tables and views were in the scope it was asked to build.
    scope_tables: int
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    cancel_requested: bool
    # For a build that did not succeed: why, as one word and a sentence.
    outcome: str | None
    detail: str
    # For one that did.
    snapshot: str | None
    report: BuildReportOut | None

    @classmethod
    def of(cls, build: BuildRecord, now: datetime, patience: BuildPatience) -> BuildOut:
        status, outcome, detail = builds.as_read(build, now, patience)
        return cls(
            id=build.id,
            status=status,
            stage=build.stage if status == "running" else "",
            done=build.done if status == "running" else 0,
            total=build.total if status == "running" else 0,
            scope_tables=len(build.scope),
            requested_at=build.requested_at,
            started_at=build.claimed_at,
            finished_at=build.finished_at,
            cancel_requested=build.cancel_requested,
            outcome=outcome,
            detail=detail,
            snapshot=build.snapshot,
            report=BuildReportOut.of(build.report) if build.report and status == "succeeded" else None,
        )


class BuildList(_Out):
    builds: list[BuildOut]


class ConnectionOut(_Out):
    """A connection. What it signs in with is not here in any form: a stored one is never returned."""

    id: uuid.UUID
    name: str
    type: str
    host: str
    port: int
    database: str
    schema_name: str
    account: str
    encrypted: bool
    created_at: datetime
    changed_at: datetime
    latest_test: ConnectionTestOut | None
    # How many tables and views its scope names. 0 when none has been chosen.
    scope_tables: int
    # Its graph: the latest build that succeeded. None when no graph has been built.
    graph: BuildOut | None
    # Whether the graph was built from the scope as it is now. None when there is no graph.
    graph_is_of_scope: bool | None
    # Its most recent build, whatever its state. The same as `graph` when that was the last thing to happen.
    latest_build: BuildOut | None
    # Decisions and notes about its graph that are not yet in it. They take effect at the next build.
    decisions_waiting: int

    @classmethod
    def of(
        cls,
        connection: Connection,
        latest: ConnectionTest | None,
        now: datetime,
        patience: Patience,
        scope_tables: int = 0,
        graph: BuildOut | None = None,
        latest_build: BuildOut | None = None,
        graph_is_of_scope: bool | None = None,
        decisions_waiting: int = 0,
    ) -> ConnectionOut:
        return cls(
            id=connection.id,
            name=connection.name,
            type=connection.type,
            host=connection.host,
            port=connection.port,
            database=connection.database,
            schema_name=connection.schema_name,
            account=connection.account,
            encrypted=connection.encrypted,
            created_at=connection.created_at,
            changed_at=connection.changed_at,
            latest_test=ConnectionTestOut.of(latest, now, patience) if latest else None,
            scope_tables=scope_tables,
            graph=graph,
            graph_is_of_scope=graph_is_of_scope,
            latest_build=latest_build,
            decisions_waiting=decisions_waiting,
        )


class ListedTable(_Out):
    """A table or view a connection offers: its name and counts."""

    name: str
    is_view: bool
    columns: int
    # The database's count of rows; None when it gave none. An estimate unless `rows_exact`.
    rows: int | None
    rows_exact: bool


class CatalogueOut(_Out):
    """What a connection's latest successful test could read. `read_at` is None when no test has succeeded yet."""

    read_at: datetime | None
    tables: list[ListedTable]
    # True when the database has more tables and views than are listed.
    truncated: bool


class ScopeOut(_Out):
    """The tables and views chosen for a connection."""

    tables: list[str]
    changed_at: datetime | None
    # Chosen names that the connection no longer offers. They are dropped when the scope is next saved.
    missing: list[str]


class ScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Bounded here; each name is checked against what the connection offers.
    tables: list[Annotated[str, Field(max_length=_FIELD)]] = Field(max_length=5_000)


class ConnectionList(_Out):
    connections: list[ConnectionOut]


class ConnectionTestList(_Out):
    tests: list[ConnectionTestOut]


# The two requests below only bound sizes. What each field may hold is checked
# by `server/connections.py`, which can say which field was wrong; a request
# that fails here gets the one fixed sentence, which says nothing useful to a
# person filling in a form.


class ConnectionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=_FIELD)
    type: str = Field(max_length=_FIELD)
    host: str = Field(max_length=_FIELD)
    port: int = Field(ge=1, le=65535)
    database: str = Field(max_length=_FIELD)
    schema_name: str = Field(default="", max_length=_FIELD)
    account: str = Field(max_length=_FIELD)
    password: str = Field(max_length=_FIELD)
    encrypted: bool = True


class ConnectionChangeRequest(BaseModel):
    """Only the fields to change. The type of a connection cannot be changed."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=_FIELD)
    host: str | None = Field(default=None, max_length=_FIELD)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = Field(default=None, max_length=_FIELD)
    schema_name: str | None = Field(default=None, max_length=_FIELD)
    account: str | None = Field(default=None, max_length=_FIELD)
    # Leave out to keep the stored one.
    password: str | None = Field(default=None, max_length=_FIELD)
    encrypted: bool | None = None


class GraphBuild(_Out):
    """Which build a graph was read from."""

    id: uuid.UUID
    built_at: datetime | None
    snapshot: str | None
    # How many tables and views it was built from, and whether that is the scope as it is now.
    scope_tables: int
    is_of_scope: bool
    # Decisions and notes made, changed or withdrawn since this graph was built. They take effect at the next build.
    decisions_waiting: int


class GraphJoinOut(JoinView):
    """A join as the graph has it, with what a person has decided about it since.

    `status` is the decision as it stands now. `usable` is still the graph's:
    whether tasks would be made with it today. They differ while `waiting`.
    """

    # confirmed, rejected or added, as recorded now; None when nobody has decided.
    decision: str | None
    # True when the decision is not yet in the graph: made, changed or withdrawn since it was built.
    waiting: bool


class GraphColumnOut(ColumnView):
    # excluded, included or marked, as recorded now; None when nobody has decided.
    decision: str | None
    waiting: bool


class GraphDescribesOut(DescribesView):
    """A code column linked to its description, with what a person has decided about the pair since.

    `status` is the graph's; `decision` is as recorded now. They differ while `waiting`.
    """

    # rejected, as recorded now; None when nobody has decided.
    decision: str | None
    waiting: bool
    # True when a person has made either column off limits since: its meanings are then not shown.
    meanings_hidden: bool


class GraphNoteOut(_Out):
    table: str
    # Empty for a note on the table itself.
    column: str
    text: str
    author: str
    waiting: bool


class GraphTableDetail(_Out):
    name: str
    is_view: bool
    rows: int | None
    columns: list[GraphColumnOut]
    joins: list[GraphJoinOut]
    notes: list[GraphNoteOut]
    describes: list[GraphDescribesOut]


class GraphTablesOut(_Out):
    build: GraphBuild
    tables: list[TableSummary]


class GraphTableOut(_Out):
    build: GraphBuild
    table: GraphTableDetail


class GraphValuesOut(_Out):
    build: GraphBuild
    page: ValuePage


class GraphJoinsOut(_Out):
    build: GraphBuild
    joins: list[GraphJoinOut]


class GraphSearchOut(_Out):
    build: GraphBuild
    result: SearchResult


class JoinDecisionOut(_Out):
    a_table: str
    a_column: str
    b_table: str
    b_column: str
    decision: str
    waiting: bool


class ColumnDecisionOut(_Out):
    table: str
    column: str
    decision: str
    waiting: bool


class DescriptionDecisionOut(_Out):
    table: str
    code: str
    description: str
    decision: str
    waiting: bool


class DecisionsOut(_Out):
    """Everything people have decided about a connection's graph, as it stands now."""

    joins: list[JoinDecisionOut]
    columns: list[ColumnDecisionOut]
    descriptions: list[DescriptionDecisionOut]
    notes: list[GraphNoteOut]
    # How many decisions and notes differ from what the graph was built with.
    waiting: int
    # Decisions the last build had nothing to apply to, in the engine's words: a column or a table that is gone.
    not_applied: list[str]


_NAME = Field(min_length=1, max_length=512)


class JoinDecisionRequest(BaseModel):
    """Confirm or reject the join between two columns, or withdraw the decision with `decision: null`."""

    model_config = ConfigDict(extra="forbid")
    from_table: Annotated[str, _NAME]
    from_column: Annotated[str, _NAME]
    to_table: Annotated[str, _NAME]
    to_column: Annotated[str, _NAME]
    decision: str | None = Field(default=None, max_length=20)


class JoinAddRequest(BaseModel):
    """Say that two columns join, where nothing proposed it."""

    model_config = ConfigDict(extra="forbid")
    from_table: Annotated[str, _NAME]
    from_column: Annotated[str, _NAME]
    to_table: Annotated[str, _NAME]
    to_column: Annotated[str, _NAME]


class ColumnDecisionRequest(BaseModel):
    """Exclude a column, include one the rules mark, mark one they miss, or withdraw with `decision: null`."""

    model_config = ConfigDict(extra="forbid")
    table: Annotated[str, _NAME]
    column: Annotated[str, _NAME]
    decision: str | None = Field(default=None, max_length=20)


class DescriptionDecisionRequest(BaseModel):
    """Reject the column the graph links as saying what a code column's codes mean, or withdraw with
    `decision: null`."""

    model_config = ConfigDict(extra="forbid")
    table: Annotated[str, _NAME]
    code: Annotated[str, _NAME]
    description: Annotated[str, _NAME]
    decision: str | None = Field(default=None, max_length=20)


class NoteRequest(BaseModel):
    """Set the note on a table, or on a column of it. An empty text removes the note."""

    model_config = ConfigDict(extra="forbid")
    table: Annotated[str, _NAME]
    column: str = Field(default="", max_length=512)
    text: str = Field(max_length=2000)


class PersonalDataConnection(_Out):
    """What one connection's graph marked as personal data. The counts are None where there is no graph."""

    id: uuid.UUID
    name: str
    has_graph: bool
    by_name: int | None
    by_values: int | None
    by_person: int | None
    # Whether the graph was built with the settings as they are now. None where there is no graph.
    built_with_these: bool | None


class PersonalDataOut(_Out):
    """How a workspace has personal data recognised and handled."""

    # Whether columns are marked at all.
    detect: bool
    # Words in a column's name that mark it.
    name_words: list[str]
    # Whether a sample of a text column's values is also tested for the shape of personal data.
    by_values: bool
    # Whether a marked column's name, as well as its values, is kept from the model.
    hide_names: bool
    # Whether a marked column may be a join key.
    join_keys: bool
    # The words used when a workspace has listed none of its own, for putting the list back.
    default_name_words: list[str]
    connections: list[PersonalDataConnection]


class PersonalDataRequest(BaseModel):
    """All five settings, as they are to be."""

    model_config = ConfigDict(extra="forbid")
    detect: bool
    # Bounded here; what a word may be is checked where it is used, which can say which word was wrong.
    name_words: list[Annotated[str, Field(max_length=200)]] = Field(max_length=1000)
    by_values: bool
    hide_names: bool
    join_keys: bool


# The shapes a task can have, as the engine names them.
RunShape = Literal["filter", "join", "aggregate", "ranking"]


class ModelChoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(min_length=1, max_length=40)
    model: str = Field(min_length=1, max_length=200)


class RunDefaults(BaseModel):
    """What a run starts with: sent to set a workspace's, and returned as what the start form begins with."""

    model_config = ConfigDict(extra="forbid")
    count: int = Field(ge=1, le=1000)
    shapes: list[RunShape] = Field(min_length=1, max_length=4)
    max_joins: int = Field(ge=0, le=3)
    repairs: int = Field(ge=0, le=3)


class RunRequest(BaseModel):
    """What a run is asked for. How many tasks is bounded again where it is used, by the installation's limit."""

    model_config = ConfigDict(extra="forbid")
    count: int = Field(ge=1, le=1000)
    shapes: list[RunShape] = Field(min_length=1, max_length=4)
    max_joins: int = Field(default=3, ge=0, le=3)
    # Times a task the checks refused goes back to the author.
    repairs: int = Field(default=2, ge=0, le=3)
    # The same seed, graph and choices draw the same outlines. One is chosen when none is given.
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    # Roles this run does with another model than the workspace's. Each is checked against what is offered.
    models: dict[str, ModelChoiceRequest | None] = Field(default_factory=dict, max_length=8)


class SpentOut(_Out):
    """What some model work came to. `cost` is of the requests that could be costed, as text; the two counts
    say what is not in it, and `complete` whether anything is missing."""

    requests: int
    # How many tokens were sent to models and received from them, as the providers reported them.
    sent: int
    received: int
    cost: str
    # Requests to a model that had no price: what they cost is not known.
    unpriced: int
    # Requests whose provider gave no token count: they are in no total.
    unreported: int
    complete: bool


class CostLineOut(SpentOut):
    """What one provider's model was asked."""

    provider: str
    model: str


class WorkCostOut(SpentOut):
    """What one run, evaluation or edit cost, by model. This application's count, not a provider's bill."""

    currency: str
    lines: list[CostLineOut]
    # For a run with accepted tasks whose whole cost is known. None otherwise: never a figure of part of it.
    for_each_accepted_task: str | None


class CostByKindOut(SpentOut):
    # run, evaluation or edit.
    kind: str


class CostByModelOut(SpentOut):
    provider: str
    model: str


class CostMonthOut(SpentOut):
    # A calendar month in UTC, as "2026-11".
    month: str


class PriceOut(_Out):
    """What a model costs for a million tokens sent and a million received, and since when. Set for the
    installation with the admin command."""

    provider: str
    model: str
    sent: str
    received: str
    since: datetime


class ModelNameOut(_Out):
    provider: str
    model: str


class CostOut(_Out):
    """A workspace's cost: this month so far, earlier months, its limit, and the prices in force."""

    currency: str
    # The calendar month, in UTC, that `spent` is of.
    month: str
    spent: SpentOut
    # None when the workspace has no limit.
    limit: str | None
    limit_reached: bool
    # The highest an owner may set the limit, as text; None when there is no ceiling. Set by whoever runs
    # the installation (docs/product/R15.md).
    ceiling: str | None
    by_kind: list[CostByKindOut]
    by_model: list[CostByModelOut]
    # Earlier months that had any work, latest first.
    earlier: list[CostMonthOut]
    prices: list[PriceOut]
    # Models this workspace's roles would use that have no price. With a limit set they cannot be used.
    no_price: list[ModelNameOut]


class CostLimitRequest(BaseModel):
    """The most a workspace's model work may cost in a calendar month, as text such as "25" or "25.50"; null
    removes the limit."""

    model_config = ConfigDict(extra="forbid")
    limit: Annotated[str, Field(max_length=32)] | None


class RunRoleOut(_Out):
    """The model one role is done by. Its name only: where it is reached, and with what key, is not here."""

    role: str
    provider: str
    model: str
    # Whether its prompts stay on this installation's machine. None for a run's own record, which does not keep it.
    local: bool | None
    # Whether the workspace chose it, where that is known. Otherwise it is the installation's own.
    chosen: bool | None = None


class RunGraphOut(_Out):
    """The graph a run would read, by what its build counted."""

    snapshot: str | None
    tables: int
    columns: int
    # Distinct stored values indexed: what a model can be shown.
    values: int
    # Columns marked as personal data, whose values are in no graph and reach no model.
    personal_columns: int


class RunReadinessOut(_Out):
    """Whether a run may start, and what it would send where (MOD-11)."""

    can_start: bool
    # When it may not: one word and a sentence saying what to do.
    code: str
    reason: str
    max_tasks: int
    # Each role's model, as the runner reported. Empty when no runner has started.
    roles: list[RunRoleOut]
    graph: RunGraphOut | None
    # Whether the names of columns marked as personal data are kept from every model, as well as their values.
    names_kept: bool
    # What the form begins with: the workspace's defaults, or the installation's where it set none.
    defaults: RunDefaults
    # Whether the workspace requires every role to use a local model.
    local_only: bool


class RunAskedOut(_Out):
    count: int
    shapes: list[str]
    max_joins: int
    repairs: int
    names_kept: bool


class LeftOutOut(_Out):
    """An outline that did not become a proposal, in words, and why."""

    outline: str
    reason: str


class RunFoundOut(_Out):
    """What proposing found."""

    outlines_drawn: int
    duplicates: int
    proposed: int
    # Outlines the designer said nobody would ask, and those it gave no usable answer for.
    refused: list[LeftOutOut]
    not_answered: list[LeftOutOut]
    # Whether each outline was tried against the database before the designer was asked, and those dropped
    # then: their own query returned nothing or held a condition that changed nothing (docs/product/R17.md).
    # A run proposed before there was a trial says it was not tried.
    tried: bool = False
    dropped_when_tried: list[LeftOutOut] = []


class RunCountsOut(_Out):
    """How many of a run's tasks stand at each status. All zero until its proposals are in."""

    pending: int = 0
    accepted: int = 0
    ambiguous: int = 0
    unsolved: int = 0
    rejected_by_the_checks: int = 0
    not_written: int = 0

    @classmethod
    def of(cls, counted: dict[str, int]) -> RunCountsOut:
        return cls(**{status.replace(" ", "_"): n for status, n in counted.items()})


class RunOut(_Out):
    """One run, as it should be shown now."""

    id: uuid.UUID
    connection_id: uuid.UUID
    connection_name: str
    # queued, running, interrupted, finished, failed, cancelled or stopped. Interrupted is a running run not
    # heard from; stopped is one that ended at the workspace's monthly limit and can be carried on.
    status: str
    # proposing or working.
    stage: str
    asked: RunAskedOut
    seed: int
    # The models that carried it out. Empty until a runner takes it.
    models: list[RunRoleOut]
    # None until its proposals are in.
    found: RunFoundOut | None
    counts: RunCountsOut
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    cancel_requested: bool
    # Why it stopped early or failed, as a sentence. Empty for a run that went to its end.
    stopped: str

    @classmethod
    def fields(
        cls, run: RunRecord, connection: Connection, counted: dict[str, int], now: datetime, patience: RunPatience
    ) -> dict[str, Any]:
        asked, found = run.asked, run.found
        return {
            "id": run.id,
            "connection_id": connection.id,
            "connection_name": connection.name,
            "status": runs.as_read(run, now, patience),
            "stage": run.stage,
            "asked": RunAskedOut(
                count=int(asked["count"]),
                shapes=[str(s) for s in asked["shapes"]],
                max_joins=int(asked["max_joins"]),
                repairs=int(asked["repairs"]),
                names_kept=bool(asked.get("hide_personal_names", False)),
            ),
            "seed": run.seed,
            "models": [
                RunRoleOut(role=role, provider=str(m.get("provider", "")), model=str(m.get("model", "")), local=None)
                for role, m in sorted(run.models.items())
            ],
            "found": RunFoundOut(
                outlines_drawn=int(found.get("outlines_drawn", 0)),
                duplicates=int(found.get("duplicates", 0)),
                proposed=int(found.get("proposed", 0)),
                refused=[LeftOutOut(**o) for o in found.get("refused", [])],
                not_answered=[LeftOutOut(**o) for o in found.get("not_answered", [])],
                tried=bool(found.get("tried", False)),
                dropped_when_tried=[LeftOutOut(**o) for o in found.get("dropped_when_tried", [])],
            )
            if run.stage != "proposing"
            else None,
            "counts": RunCountsOut.of(counted),
            "requested_at": run.requested_at,
            "started_at": run.claimed_at,
            "finished_at": run.finished_at,
            "cancel_requested": run.cancel_requested,
            "stopped": run.stopped,
        }

    @classmethod
    def of(
        cls, run: RunRecord, connection: Connection, counted: dict[str, int], now: datetime, patience: RunPatience
    ) -> RunOut:
        return cls(**cls.fields(run, connection, counted, now, patience))


class RunCheckOut(_Out):
    """One check of one attempt: its name, whether it passed, and its sentence."""

    name: str
    passed: bool
    detail: str


class SolverRunOut(_Out):
    """One solver run of the last check: the SQL it wrote from the question alone, and how that ended."""

    run: int | None
    provider: str
    model: str
    sql: str | None
    outcome: str


class RunAttemptOut(_Out):
    """One attempt at a task. With no question and no SQL, the author gave no usable answer, and `error` says why."""

    question: str | None
    sql: str | None
    error: str
    checks: list[RunCheckOut]
    solver_runs: list[SolverRunOut]


class RunTaskOut(_Out):
    """One task of a run. Its title, question and SQL were written by a model: text, to be shown as text.

    No result is here. An accepted task's expected result is in its package.
    """

    id: uuid.UUID
    place: int
    title: str
    shape: str
    difficulty: str
    # pending, accepted, ambiguous, unsolved, rejected by the checks, or not written.
    status: str
    question: str
    # For a task that was not accepted: the check that refused its last attempt, and that check's sentence.
    failed_check: str
    reason: str
    attempts: list[RunAttemptOut]
    advisory: list[RunCheckOut]
    packaged: bool
    decided_at: datetime | None
    # For an accepted task: the task it became, and how that stands in review (waiting, approved, rejected).
    task_id: uuid.UUID | None
    review: str | None

    @classmethod
    def of(cls, task: RunTaskRecord, became: uuid.UUID | None = None, review: str | None = None) -> RunTaskOut:
        return cls(
            task_id=became,
            review=review,
            id=task.id,
            place=task.place,
            title=task.title,
            shape=task.shape,
            difficulty=task.difficulty,
            status=task.status,
            question=task.question,
            failed_check=task.failed_check,
            reason=task.reason,
            attempts=[
                RunAttemptOut(
                    question=a.get("question"),
                    sql=a.get("sql"),
                    error=str(a.get("error") or ""),
                    checks=[RunCheckOut(**c) for c in a.get("checks", [])],
                    solver_runs=[
                        SolverRunOut(
                            run=r.get("run"),
                            provider=str(r.get("provider", "")),
                            model=str(r.get("model", "")),
                            sql=r.get("sql"),
                            outcome=str(r.get("outcome", "")),
                        )
                        for r in a.get("solver_runs", [])
                    ],
                )
                for a in task.attempts
            ],
            advisory=[RunCheckOut(**c) for c in task.advisory],
            packaged=task.package is not None,
            decided_at=task.decided_at,
        )


class RunDetailOut(RunOut):
    """A run with every task, and what it cost."""

    tasks: list[RunTaskOut]
    cost: WorkCostOut


class RunList(_Out):
    runs: list[RunOut]


class TaskSummaryOut(_Out):
    """An accepted task, as a list shows it. Its title was written by a model: text, to be shown as text."""

    id: uuid.UUID
    connection_id: uuid.UUID
    connection_name: str
    run_id: uuid.UUID
    title: str
    shape: str
    difficulty: str
    # The tables its reference SQL reads.
    tables: list[str]
    # The revision that is the task as it stands, and how that revision stands in review:
    # waiting, approved or rejected. Rejected here always means rejected in review.
    revision: int
    standing: str
    created_at: datetime
    # Of the review that gave it its standing. None while it waits.
    reviewed_at: datetime | None
    reviewed_by: str | None
    # How its data stands: answers (its reference SQL still returned its recorded result when last checked),
    # stale (it no longer does), or not_checked. And when the check that says so was made.
    data: str
    data_checked_at: datetime | None


class TaskCountsOut(_Out):
    waiting: int
    approved: int
    rejected: int


class TaskDataCountsOut(_Out):
    """How many tasks have data standing at each. Tasks rejected in review are left out: no check covers them."""

    answers: int
    stale: int
    not_checked: int


class TaskList(_Out):
    tasks: list[TaskSummaryOut]
    # How many tasks match what was asked for, of which `tasks` is one page.
    total: int
    # How many tasks of the workspace stand at each, whatever was asked for.
    counts: TaskCountsOut
    data_counts: TaskDataCountsOut


class ChangedTableOut(_Out):
    """A table a task reads that had changed since the task was validated, and how. A name and a few words."""

    table: str
    how: str


class TaskDataCheckOut(_Out):
    """What one check found of one revision of a task. No row of any result is here."""

    # answers, stale or not_checked.
    standing: str
    # Why it is stale, or why it could not be checked. Empty when it answers.
    reason: str
    changed: list[ChangedTableOut]
    checked_at: datetime
    # person, or build: the check followed a build of the connection's graph by itself.
    origin: str


class DataCheckOut(_Out):
    """One check of whether a connection's tasks still return their results."""

    id: uuid.UUID
    connection_id: uuid.UUID
    # queued, running, finished or failed. A check that went silent reads as failed.
    status: str
    # Why it failed, as a sentence. Empty otherwise.
    stopped: str
    origin: str
    requested_by: str | None
    requested_at: datetime
    finished_at: datetime | None
    # The one task it checks. None for all of the connection's tasks.
    task_id: uuid.UUID | None
    # How many tasks it set out to check (None until it is taken up), and what it has found so far.
    tasks: int | None
    answers: int
    stale: int
    not_checked: int


class DataCheckList(_Out):
    """A connection's checks, the newest first, and whether one may start now."""

    checks: list[DataCheckOut]
    can_start: bool
    code: str
    reason: str
    # How many tasks a check would cover: those not rejected in review.
    tasks: int


class TaskReviewOut(_Out):
    """One review. The latest is the task's standing; earlier ones are kept."""

    number: int
    revision: int
    decision: str
    # For a rejection, which of the fixed reasons. Empty for an approval.
    reason: str
    note: str
    reviewed_by: str | None
    reviewed_at: datetime


class TaskTableOut(_Out):
    """A table the task reads: whether it is now as it was when the task was validated, as far as the graph knows."""

    name: str
    # unchanged, changed, not_in_graph or not_known.
    state: str
    detail: str


class TaskJoinOut(_Out):
    """A join the task follows, and how it stands now."""

    from_table: str
    from_column: str
    to_table: str
    to_column: str
    in_graph: bool
    # Whether tasks would be made with it today. None when it is not in the graph.
    usable: bool | None
    # confirmed, rejected or added, as recorded now; None when nobody has decided.
    decision: str | None
    # True when that decision is not in the graph yet.
    waiting: bool


class TaskGraphOut(_Out):
    """How the part of the graph a task uses stands in the connection's graph as it is now."""

    built_at: datetime | None
    snapshot: str | None
    tables: list[TaskTableOut]
    joins: list[TaskJoinOut]


class TaskSetRef(_Out):
    """A task set, named."""

    id: uuid.UUID
    name: str


class TaskOut(TaskSummaryOut):
    """One task in full. The result's rows are values from the customer's database; nothing here is a secret
    of this installation."""

    # The hash of the expected result as recorded when the task was accepted. None where that was not recorded.
    # Named a fingerprint here: no response has a field named for a hash, so that none can carry a secret's.
    result_fingerprint: str | None
    # The snapshot of the graph it was validated on.
    snapshot: str
    # Its package's contents, with the first rows of its result. None when the package cannot be read,
    # and `package_problem` then says why.
    package: PackageView | None
    package_problem: str
    # None when there is no graph to compare with or it cannot be read; `graph_problem` then says which.
    graph: TaskGraphOut | None
    graph_problem: str
    reviews: list[TaskReviewOut]
    # The reasons a rejection may give, in the order to offer them.
    rejection_reasons: list[str]
    # The task sets it is in now, by name.
    sets: list[TaskSetRef]
    # How many revisions the task has. More than one: it was edited by a person.
    revisions: int
    # Of the revision shown: whether a person's edit made it, whether that edit's SQL left the outline the
    # task was drawn from, and how many edits the checks refused before it (of which, by solver agreement).
    edited: bool
    # What made the revision shown: generated by a run, edited by a person, or revalidated (the same task,
    # put through the checks again on the data as it then was).
    origin: str
    left_outline: bool
    refused_before: int
    refused_by_solvers: int
    # The latest check of this revision's data that learned something. None when there is none.
    data_check: TaskDataCheckOut | None
    # Every check of this revision, the latest first, those that could not be made among them.
    data_checks: list[TaskDataCheckOut]


class TaskEditOut(_Out):
    """One edit of a task: what a person asked it to become, and how the checks decided. Text, shown as text.

    No result row is here. A passed edit's expected result is in the package of the revision it became.
    """

    id: uuid.UUID
    # edit, or revalidation: the same title, question and SQL, checked again because the data moved.
    kind: str
    from_revision: int
    title: str
    question: str
    sql: str
    # queued, checking, passed, refused or failed. Failed: no check decided it, and `reason` says why.
    status: str
    # accepted; for a refused edit a run's words (rejected by the checks, ambiguous, unsolved); for a failed
    # one, why in one word.
    outcome: str | None
    failed_check: str
    reason: str
    checks: list[RunCheckOut]
    solver_runs: list[SolverRunOut]
    # The revision it became. None unless it passed.
    revision: int | None
    requested_by: str | None
    requested_at: datetime
    claimed_at: datetime | None
    finished_at: datetime | None
    # What its check cost. Given where one edit is read; None in a list.
    cost: WorkCostOut | None = None


class TaskEditList(_Out):
    edits: list[TaskEditOut]


class TaskEditModelOut(_Out):
    """The model a role of the check uses. Names only."""

    role: str
    provider: str
    model: str
    local: bool


class TaskEditFormOut(_Out):
    """What an edit starts from, and whether one may be submitted now."""

    # The task's current revision and its title, question and SQL. The three are None when its package
    # cannot be read; `package_problem` then says why, and no edit can be submitted.
    revision: int
    title: str | None
    question: str | None
    sql: str | None
    package_problem: str
    can_submit: bool
    # Empty when one may be submitted. Otherwise why not, as one word and a sentence.
    code: str
    reason: str
    # The edit that is waiting or being checked, when there is one.
    under_way: TaskEditOut | None
    # The models the check would use: the solver, and the describer when there is one.
    models: list[TaskEditModelOut]
    # The hard checks, in the order they run. None can be skipped.
    checks: list[str]
    max_title: int
    max_question: int
    max_sql: int


class TaskEditRequest(BaseModel):
    """An edit of the named revision, which must be the task's current one."""

    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1, le=1_000_000)
    title: str = Field(max_length=10_000)
    question: str = Field(max_length=50_000)
    sql: str = Field(max_length=200_000)


class TaskRevisionSummary(_Out):
    """One revision of a task, as a list shows it."""

    number: int
    # Whether it is the task as it stands.
    current: bool
    title: str
    # "not measured" for both when a person's SQL left the task's outline.
    shape: str
    difficulty: str
    tables: list[str]
    # generated by a run, edited by a person, or revalidated: the same task on the data as it then was.
    origin: str
    made_by: str | None
    created_at: datetime
    left_outline: bool
    refused_before: int
    refused_by_solvers: int
    # How this revision stands in review: waiting, approved or rejected.
    standing: str
    result_fingerprint: str | None


class TaskCurrentOut(_Out):
    """A moment at which a revision became the task as it stands."""

    revision: int
    # The revision that was current before. None for the first.
    was: int | None
    # generated, edited or restored.
    why: str
    by: str | None
    at: datetime


class TaskRevisionList(_Out):
    current: int
    revisions: list[TaskRevisionSummary]
    # Which revision became current when, the latest first.
    history: list[TaskCurrentOut]


class TaskRevisionOut(TaskRevisionSummary):
    """One revision in full: its package with the first rows of its result, and every review of it."""

    snapshot: str
    package: PackageView | None
    package_problem: str
    reviews: list[TaskReviewOut]


class TaskCompareLineOut(_Out):
    # both, a or b: the line is in both revisions' SQL, or only in the first or the second.
    side: str
    text: str


class TaskCompareOut(_Out):
    """Two revisions of one task side by side. Each `changed` is None when a package could not be read."""

    a: TaskRevisionOut
    b: TaskRevisionOut
    title_changed: bool | None
    question_changed: bool | None
    sql_changed: bool | None
    tables_changed: bool | None
    # Whether one has an outline and the other has none.
    outline_changed: bool | None
    # Whether the two expected results are the same, by their recorded hashes. None where one was not recorded.
    same_result: bool | None
    sql_lines: list[TaskCompareLineOut]


class TaskReviewRequest(BaseModel):
    """A review of the named revision. What a reason may be, and when a note is needed, is checked where it is used."""

    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1, le=1_000_000)
    decision: Literal["approved", "rejected"]
    reason: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=_FIELD)


class TaskReviewedOut(TaskSummaryOut):
    """A task as it stands after a review, with every review of it."""

    reviews: list[TaskReviewOut]


class MemberOut(_Out):
    """A member of a workspace."""

    id: uuid.UUID
    name: str
    email: str
    # owner, editor or viewer.
    role: str
    joined_at: datetime
    # Whether this is the person asking.
    you: bool


class InvitationOut(_Out):
    """An invitation that is waiting. Its link is not here: that is shown once, when it is made."""

    id: uuid.UUID
    email: str
    role: str
    invited_by: str | None
    created_at: datetime
    expires_at: datetime
    # Whether its time has passed. It can no longer be accepted; it is listed so that an owner sees it ended.
    ended: bool


class MemberList(_Out):
    members: list[MemberOut]
    # Invitations neither used nor withdrawn. Empty for anyone but an owner: they name people who are not members.
    invitations: list[InvitationOut]


class MemberRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["owner", "editor", "viewer"]


class InvitationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=1, max_length=320)
    role: Literal["owner", "editor", "viewer"]


class InvitationMade(InvitationOut):
    """An invitation just made, with its link. The link is in no answer after this one."""

    link: str


class InvitationLookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=_FIELD)


class InvitationFor(_Out):
    """What an invitation is for, shown to whoever holds its link."""

    workspace: str
    email: str
    role: str
    expires_at: datetime
    # Whether the address has an account already: it then signs in to accept, and otherwise makes one.
    has_account: bool


class InvitationAcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=_FIELD)
    # For a person with no account. Checked where they are used, by the rules any account follows.
    name: str = Field(default="", max_length=200)
    password: str = Field(default="", max_length=_FIELD)


class InvitationAccepted(_Out):
    workspace_id: uuid.UUID
    workspace: str
    role: str
    user: Account


class AuditEntryOut(_Out):
    """One entry of the audit log: who did what, to what, when. Never changed once written."""

    id: uuid.UUID
    at: datetime
    # The address of the person who did it, as it was then; or "admin command".
    actor: str
    # What was done, as the application names it: "member.role_changed".
    action: str
    # Which kind of thing it is about: members, connections, graph, runs, tasks or settings. Empty for none.
    kind: str
    # What it was done to: a connection's name, a person's address.
    target: str
    # What was recorded with it. Names, counts and choices; never a password, a key or a row of data.
    details: dict[str, Any]


class AuditPage(_Out):
    entries: list[AuditEntryOut]
    # How many entries match what was asked for, of which `entries` is one page.
    total: int
    # Everyone with an entry in this workspace's log, to narrow it by.
    actors: list[str]
    # The kinds the log can be narrowed by, in the order to offer them.
    kinds: list[str]


class ModelOfferOut(_Out):
    """What one provider offers: the names of its models, or why they are not known."""

    provider: str
    # Whether prompts sent to it stay on this installation's machine.
    local: bool
    models: list[str]
    problem: str
    reported_at: datetime


class ModelSettingsOut(_Out):
    """Which model does each role in the workspace, and what there is to choose from."""

    # Each role as it stands: the workspace's choice, or else the installation's own.
    roles: list[RunRoleOut]
    # The installation's own model for each role, which a role goes back to when the workspace chooses none.
    installation: list[RunRoleOut]
    offers: list[ModelOfferOut]
    # Whether every role must use a provider whose prompts stay on this installation.
    local_only: bool


class ModelSettingsRequest(BaseModel):
    """Each role's model as it is to be. A role given as null, or left out, uses the installation's own."""

    model_config = ConfigDict(extra="forbid")
    roles: dict[str, ModelChoiceRequest | None] = Field(default_factory=dict, max_length=8)
    local_only: bool


class RunDefaultsOut(RunDefaults):
    # The most tasks one run may be asked for on this installation.
    max_tasks: int
    # Whether the workspace set these. Otherwise they are the installation's.
    set_by_workspace: bool


class TaskSetSummary(_Out):
    """A task set: a working list of approved tasks of one connection."""

    id: uuid.UUID
    connection_id: uuid.UUID
    connection_name: str
    name: str
    note: str
    # How many tasks it holds now.
    tasks: int
    created_at: datetime
    changed_at: datetime
    # The number of its latest frozen version. None for a set that was never frozen.
    latest_version: int | None


class TaskSetVersionSummary(_Out):
    """A frozen version of a set, as a list shows it."""

    number: int
    note: str
    tasks: int
    # A hash over its tasks in order. The same fingerprint means the same tasks with the same expected results.
    fingerprint: str
    frozen_at: datetime
    frozen_by: str | None


class TaskSetList(_Out):
    sets: list[TaskSetSummary]


class Blocker(_Out):
    """Something that stops a set being frozen: one word, a sentence, and the tasks it is about."""

    code: str
    message: str
    task_ids: list[uuid.UUID]


class TaskSetOut(TaskSetSummary):
    """A set with its tasks in the order they were added, and what stops it being frozen as it stands."""

    items: list[TaskSummaryOut]
    blockers: list[Blocker]
    # What a person freezing should know and that does not stop it: tasks not checked since the graph was
    # last built.
    notes: list[Blocker]
    # The most tasks a set may hold.
    max_tasks: int
    # Its frozen versions, the latest first.
    versions: list[TaskSetVersionSummary]


class TaskSetCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: uuid.UUID
    name: str = Field(min_length=1, max_length=_FIELD)
    note: str = Field(default="", max_length=_FIELD * 2)


class TaskSetChangeRequest(BaseModel):
    """The name and the note as they are to be."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=_FIELD)
    note: str = Field(default="", max_length=_FIELD * 2)


class TaskSetAddRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class TaskSetCheckItem(_Out):
    """What is known of one task of a set before it is frozen."""

    task_id: uuid.UUID
    # Whether its package can be read and is as it was when the task was accepted. If not, `problem` says why.
    readable: bool
    problem: str
    # unchanged, changed or not_known: whether the tables it reads are as its package recorded them, as far as
    # the connection's graph knows.
    data_state: str
    detail: str


class TaskSetCheckOut(_Out):
    """A set's tasks looked at before freezing. Changed data does not stop a set being frozen; a package that
    cannot be read does."""

    tasks: list[TaskSetCheckItem]
    # When the graph the tasks' tables were compared with was built. None when there is none.
    graph_built_at: datetime | None


class FreezeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=_FIELD * 2)


class TaskSetVersionItemOut(_Out):
    """One task of a frozen version, as it was frozen, and how the task stands now."""

    place: int
    task_id: uuid.UUID
    title: str
    shape: str
    difficulty: str
    # The revision of the task the version holds; the hash of that revision's expected result; and the hash
    # of its question, reference SQL and result together, which its package is checked against.
    revision: int
    result_fingerprint: str
    content_fingerprint: str
    # Whether its data had changed as far as the graph knew when it was frozen: unchanged, changed, not_known.
    data_state: str
    # How the task stands in review now, and its current revision. Neither changes the version: they say
    # what has happened to the task since.
    standing_now: str
    current_revision: int


class TaskSetVersionOut(TaskSetVersionSummary):
    """A frozen version in full. Nothing in it changes."""

    set_id: uuid.UUID
    # The set's name when it was frozen, and its name now.
    set_name: str
    set_name_now: str
    connection_id: uuid.UUID
    connection_name: str
    items: list[TaskSetVersionItemOut]


class EvaluationSolverChoice(_Out):
    """A solver as it is asked for: how it is shown the database, and the model that writes its SQL."""

    show: str
    provider: str
    model: str


class EvaluationSolverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    show: str = Field(min_length=1, max_length=40)
    provider: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)


class EvaluationRequest(BaseModel):
    """The solvers to give a version to. One attempt is made for each task and solver."""

    model_config = ConfigDict(extra="forbid")

    solvers: list[EvaluationSolverRequest] = Field(min_length=1, max_length=20)


class EvaluationOfferOut(_Out):
    """What one provider of this installation offers, by name."""

    provider: str
    local: bool
    models: list[str]
    # Why what it offers is not known. Empty when it is.
    problem: str


class EvaluationFormOut(_Out):
    """What the form to start an evaluation begins with, and whether one may start."""

    can_start: bool
    code: str
    reason: str
    # The ways a solver can be shown the database, in the order to offer them.
    ways: list[str]
    max_solvers: int
    # What the form starts with: each way of showing, on the workspace's solver model.
    solvers: list[EvaluationSolverChoice]
    offers: list[EvaluationOfferOut]
    # Whether the workspace keeps everything on this installation: a solver whose model is not local is refused.
    local_only: bool
    # How many tasks the version holds, so that the form can say how many attempts will be made.
    tasks: int
    graph_built_at: datetime | None


class EvaluationSolverOut(EvaluationSolverChoice):
    """One solver of an evaluation, with its figures: tasks solved, of the tasks judged that it has attempted."""

    # Its place in the evaluation's list, from 0.
    number: int
    solved: int
    attempted: int


class EvaluationOut(_Out):
    """One evaluation, as it should be shown now. Every figure is over the tasks judged, one attempt each."""

    id: uuid.UUID
    connection_id: uuid.UUID
    connection_name: str
    set_id: uuid.UUID
    # The set's name as the version froze it.
    set_name: str
    version: int
    fingerprint: str
    # queued, running, interrupted, finished, failed or cancelled.
    status: str
    # checking (its packages, against the version's record) or working.
    stage: str
    stopped: str
    cancel_requested: bool
    requested_at: datetime
    requested_by: str | None
    started_at: datetime | None
    finished_at: datetime | None
    # The graph its solvers are shown. None when that build is no longer kept.
    graph_built_at: datetime | None
    solvers: list[EvaluationSolverOut]
    # The version's tasks; those that could be judged; those that could not; those not yet looked at.
    tasks: int
    judged: int
    not_judged: int
    pending: int


class EvaluationList(_Out):
    evaluations: list[EvaluationOut]


class EvaluationAttemptSummary(_Out):
    solver: int
    solved: bool
    # In words: "exact", "a different result", or why it could not be judged.
    outcome: str


class EvaluationTaskOut(_Out):
    """One task of the version in an evaluation."""

    place: int
    task_id: uuid.UUID
    title: str
    shape: str
    difficulty: str
    # pending, judged or not_judged. A task not judged is left out of every figure.
    standing: str
    # Why it was not judged. Empty otherwise.
    reason: str
    attempts: list[EvaluationAttemptSummary]


class EvaluationDetailOut(EvaluationOut):
    results: list[EvaluationTaskOut]
    # What asking its solvers cost.
    cost: WorkCostOut


class EvaluationAttemptOut(EvaluationAttemptSummary):
    """One attempt in full. The SQL is what a model wrote, as text. The rows it returned are not kept."""

    sql: str
    tables_shown: list[str]
    # Whether every table the task's reference reads was among those shown. None when that is not known.
    reference_tables_shown: bool | None
    provider: str
    model: str
    decided_at: datetime


class EvaluationTaskDetailOut(_Out):
    """A task's attempts in full, with its question. Its reference SQL and expected result are not here."""

    place: int
    task_id: uuid.UUID
    title: str
    # None when the task's package could not be read just now; `question_problem` says why.
    question: str | None
    question_problem: str
    standing: str
    reason: str
    attempts: list[EvaluationAttemptOut]


class EvaluationPairOut(_Out):
    """One solver of each of two evaluations, counted over the tasks judged in both."""

    first: int
    second: int
    both: int
    first_only: int
    second_only: int
    neither: int


class EvaluationCompareTaskOut(_Out):
    place: int
    task_id: uuid.UUID
    title: str
    first_standing: str
    second_standing: str
    # Whether each solver solved it, in each evaluation's own order. None where there is no attempt.
    first: list[bool | None]
    second: list[bool | None]


class EvaluationCompareOut(_Out):
    """Two finished evaluations of one version, side by side."""

    first: EvaluationOut
    second: EvaluationOut
    # Whether both showed their solvers the same build of the graph.
    same_graph: bool
    # Tasks left out of every pair's counts because one of the two evaluations did not judge them.
    left_out: int
    pairs: list[EvaluationPairOut]
    tasks: list[EvaluationCompareTaskOut]
