"""The reader: opens graph stores and task packages read-only and answers questions about them, for the API
(docs/platform/P4.md, docs/platform/P6.md).

    GTF_DATA_DIR=... GTF_READER_TOKEN=... uvicorn --factory graph_task_factory.workers.reader:create_app --port 8100

The API may not import the engine, and an open store is held whole in memory,
so the screens that show a graph are served from here. The reader knows nothing
of people, workspaces or sessions: the API decides who may see what, finds the
connection's current build, and asks for that connection and build by id.

- **Read-only.** Stores are opened read-only; nothing here can change one.
- **Paths are made of ids.** A connection and a build are named by UUIDs, which
  the framework checks before any handler runs. A table or a column is named in
  the query string and is checked against the graph, never put in a path.
- **A package is read through `utils/task_package.py`,** which checks it first.
  One that is missing or damaged is refused with the reason. Its path is made
  of three ids; nothing else can be asked for.
- **A token is required.** The reader is not reachable from outside the
  installation, and it also refuses a request that does not carry the token
  only the API is given. With no token set, it refuses everything.
- **A few stores are kept open,** the most recently used. One opened beyond the
  limit closes the one used longest ago.
- **One thread touches the stores.** A Relate connection may be used only from
  the thread that opened it, so every store is opened, asked and closed on one
  thread of the reader's own, and requests take turns.
"""

from __future__ import annotations

import hmac
import io
import json
import logging
import os
import re
import sys
import uuid
import zipfile
from collections import OrderedDict
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, Response

from graph_task_factory.engine.errors import GraphError
from graph_task_factory.engine.export import schema_of
from graph_task_factory.engine.graph import BuildOptions, GraphStore
from graph_task_factory.engine.graph.store import usable_join
from graph_task_factory.utils import export_records, package_view, task_package
from graph_task_factory.utils.graph_view import (
    MEANINGS_SHOWN,
    ColumnView,
    DescribesView,
    JoinList,
    JoinView,
    MeaningView,
    NoteView,
    SearchHit,
    SearchResult,
    TableList,
    TableSummary,
    TableView,
    ValueHomeView,
    ValuePage,
    ValueRow,
)
from graph_task_factory.utils.logs import keep_queries_out_of_the_access_log
from graph_task_factory.utils.package_view import (
    ArchiveRequest,
    CheckRequest,
    CheckResult,
    ExportRequest,
    GraphStateView,
    PackageCheck,
    PackageView,
    TableStateView,
)
from graph_task_factory.utils.production import (
    DEVELOPMENT,
    DEVELOPMENT_NOTICE,
    PRODUCTION,
    UnsafeConfiguration,
    environment_of,
    refuse_if_unsafe,
)
from graph_task_factory.workers import stores
from graph_task_factory.workers.production import READER, reader_findings
from graph_task_factory.workers.settings import DATA_DIR_ENV

log = logging.getLogger(__name__)

TOKEN_ENV, OPEN_STORES_ENV = "GTF_READER_TOKEN", "GTF_READER_OPEN_STORES"  # noqa: S105  (a setting's name)

# The most values of a column in one answer, and how many when none is asked for.
MAX_PAGE, PAGE = 500, 100
# The most rows of a task's expected result in one answer. The whole result is in the download.
MAX_RESULT_ROWS = 1000
# The most tables one question about their state may name: a task reads four at most.
MAX_STATE_TABLES = 20
# Similar values looked up for one search. Each costs a query to the store.
SIMILAR = 10
# The confidence from which an inferred join may make a task: the engine's default for a build.
TRUST_FROM = BuildOptions().trust_joins_from


class SettingsError(Exception):
    """A setting cannot be used."""


@dataclass(frozen=True)
class ReaderSettings:
    data_dir: Path
    # What the API must send. Kept out of the settings' text.
    token: str = field(default="", repr=False)
    # development or production. In production the reader refuses to start on an unsafe configuration.
    environment: str = DEVELOPMENT
    # Stores kept open at once. A guess: one holds about 340 MB at the cap on values.
    open_stores: int = 3

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ReaderSettings:
        if not env.get(DATA_DIR_ENV, "").strip():
            raise SettingsError(f"Set {DATA_DIR_ENV} to the folder graphs are kept in")
        raw = env.get(OPEN_STORES_ENV, "").strip()
        if raw and (not raw.isdigit() or int(raw) < 1):
            raise SettingsError(f"{OPEN_STORES_ENV} must be a whole number, at least 1")
        try:
            environment = environment_of(env)
        except ValueError as e:
            raise SettingsError(str(e)) from e
        return cls(
            Path(env[DATA_DIR_ENV].strip()),
            env.get(TOKEN_ENV, "").strip(),
            open_stores=int(raw) if raw else cls.open_stores,
            environment=environment,
        )


class Problem(Exception):
    """An answer that is not a success: a status, a code for the API, and a sentence."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _not_in_graph(what: str) -> Problem:
    return Problem(404, "not_in_graph", f"{what} is not in this graph.")


class OpenStores:
    """The stores this process has open, the most recently used last, and the one thread that touches them.

    A Relate connection may be used only from the thread that opened it (found
    by trying: it raises otherwise), and the web framework answers requests on
    many threads. So every store is opened, asked and closed on one thread kept
    for the purpose, and a request waits its turn for it. That also means one
    question at a time, which is the cautious reading of what Relate allows.
    """

    def __init__(self, data_dir: Path, limit: int) -> None:
        self._data_dir, self._limit = data_dir, limit
        self._open: OrderedDict[tuple[uuid.UUID, uuid.UUID], GraphStore] = OrderedDict()
        self._thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="graph-stores")

    def _get(self, key: tuple[uuid.UUID, uuid.UUID]) -> GraphStore:
        """The store for a connection's build, opened if it is not. Runs on the stores' thread."""
        if key in self._open:
            self._open.move_to_end(key)
            return self._open[key]
        path = stores.connection_dir(self._data_dir, key[0]) / str(key[1])
        try:
            store = GraphStore.open(path)
        except GraphError as e:
            if not path.is_dir():
                raise Problem(404, "no_store", "There is no graph for that build.") from e
            # A store of another format, or one that Relate cannot open.
            log.error("the store of build %s could not be opened: %s", key[1], e)
            raise Problem(409, "store_unreadable", "That graph cannot be read. Build it again.") from e
        self._open[key] = store
        while len(self._open) > self._limit:
            _, oldest = self._open.popitem(last=False)
            oldest.close()
        return store

    def ask[T](self, connection_id: uuid.UUID, build_id: uuid.UUID, question: Callable[[GraphStore], T]) -> T:
        """Put a question to a store and wait for the answer. Whatever the question raises is raised here."""
        return self._thread.submit(lambda: question(self._get((connection_id, build_id)))).result()

    @property
    def open_now(self) -> list[tuple[uuid.UUID, uuid.UUID]]:
        return self._thread.submit(lambda: list(self._open)).result()

    def close(self) -> None:
        """Close every store, on the thread that opened them, and stop that thread."""

        def close_all() -> None:
            for store in self._open.values():
                store.close()
            self._open.clear()

        self._thread.submit(close_all).result()
        self._thread.shutdown()


def _join(j: dict[str, Any]) -> JoinView:
    return JoinView(
        from_table=j["from_table"],
        from_column=j["from_column"],
        to_table=j["to_table"],
        to_column=j["to_column"],
        origin=j["origin"],
        status=j.get("status"),
        evidence=j.get("evidence"),
        measured=j.get("measured"),
        shared=j.get("shared"),
        overlap_from=j.get("overlap_from"),
        overlap_to=j.get("overlap_to"),
        unique_from=j.get("unique_from"),
        unique_to=j.get("unique_to"),
        cardinality=j.get("cardinality"),
        confidence=j.get("confidence"),
        partial=j.get("partial"),
        blocked=j.get("blocked"),
        usable=usable_join(j, TRUST_FROM),
    )


def _tables(store: GraphStore) -> TableList:
    schema, source = store.read_schema(), store.source()
    rows = {t["name"]: t["rows"] for t in store.snapshot_tables()}
    values = store.values_per_column()
    joins: dict[str, int] = {}
    for j in store.joins():
        for name in {j["from_table"], j["to_table"]}:
            joins[name] = joins.get(name, 0) + 1
    return TableList(
        snapshot=source.get("snapshot"),
        built_at=str(source["built_at"]) if source.get("built_at") is not None else None,
        tables=[
            TableSummary(
                name=t.name,
                is_view=t.is_view,
                columns=len(t.columns),
                rows=rows.get(t.name),
                indexed_columns=sum(1 for c in t.columns if values.get((t.name, c.name))),
                values=sum(values.get((t.name, c.name), 0) for c in t.columns),
                joins=joins.get(t.name, 0),
            )
            for t in schema.tables
        ],
    )


def _table(store: GraphStore, name: str) -> TableView:
    table = next((t for t in store.read_schema().tables if t.name == name), None)
    if table is None:
        raise _not_in_graph("That table")
    facts = {f.column: f for f in store.column_facts(name)}
    values = store.values_per_column()
    rows = next((t["rows"] for t in store.snapshot_tables() if t["name"] == name), None)
    columns = []
    for c in table.columns:
        f = facts.get(c.name)
        columns.append(
            ColumnView(
                name=c.name,
                native_type=c.native_type,
                data_type=c.data_type.value,
                nullable=c.nullable,
                in_primary_key=c.name in table.primary_key,
                role=f.role if f else "",
                role_reason=f.role_reason if f else "",
                rows_read=f.rows_read if f else None,
                non_null=f.non_null if f else None,
                distinct=f.distinct if f else None,
                max_length=f.max_length if f else None,
                avg_length=f.avg_length if f else None,
                sampled=bool(f and f.sampled),
                indexed=bool(f and f.indexed),
                not_indexed_reason=f.not_indexed_reason if f else "",
                values_truncated=bool(f and f.values_truncated),
                values=values.get((name, c.name), 0),
                personal_data=f.personal_data if f else "",
                excluded=bool(f and f.excluded),
                included=f.included if f else "",
            )
        )
    return TableView(
        name=table.name,
        is_view=table.is_view,
        rows=rows,
        columns=columns,
        joins=[_join(j) for j in store.joins(name)],
        notes=[NoteView(**n) for n in store.notes([name])],
        describes=[
            DescribesView(
                code=d["code"],
                description=d["description"],
                status=d["status"],
                codes=len(d["meanings"]),
                meanings=[MeaningView(code=c, meaning=m) for c, m in list(d["meanings"].items())[:MEANINGS_SHOWN]],
            )
            for d in store.describes(name)
        ],
    )


def _values(store: GraphStore, table: str, column: str, offset: int, limit: int) -> ValuePage:
    known = next((t for t in store.read_schema().tables if t.name == table), None)
    if known is None or all(c.name != column for c in known.columns):
        raise _not_in_graph("That column")
    found = store.values_of(table, column)
    page = found[offset : offset + limit]
    return ValuePage(
        table=table, column=column, total=len(found), offset=offset, values=[ValueRow(value=v, rows=n) for v, n in page]
    )


def _joins(store: GraphStore, table: str | None) -> JoinList:
    if table is not None and all(t.name != table for t in store.read_schema().tables):
        raise _not_in_graph("That table")
    return JoinList(joins=[_join(j) for j in store.joins(table)])


def _state(store: GraphStore, tables: list[str]) -> GraphStateView:
    """How the named tables stand in this graph, and the joins among them. A table not in the graph is left out."""
    wanted = set(tables)
    states = [TableStateView(**t) for t in store.snapshot_tables() if t["name"] in wanted]
    among = [j for j in store.joins() if j["from_table"] in wanted and j["to_table"] in wanted]
    return GraphStateView(snapshot=store.source()["snapshot"] or "", tables=states, joins=[_join(j) for j in among])


def _package(data_dir: Path, connection_id: uuid.UUID, run_id: uuid.UUID, task_id: uuid.UUID, rows: int) -> PackageView:
    """A task's package, checked and then read. The folder is named by three ids and by nothing else."""
    folder = stores.existing_package(data_dir, connection_id, run_id, task_id)
    if not folder.is_dir():
        raise Problem(404, "no_package", "This task's package is not on this installation.")
    try:
        return package_view.view(task_package.read(folder), rows)
    except task_package.PackageError as e:
        # The reason names the folder, which is an id, and what is wrong with it; never a value from inside it.
        log.error("the package of task %s could not be read: %s", task_id, e)
        raise Problem(409, "package_unreadable", f"This task's package cannot be read: {e}.") from e


def _check(data_dir: Path, wanted: CheckRequest) -> CheckResult:
    """Each package named: the hash of its expected result and the state of its tables, or why it cannot be read."""
    checks = []
    for item in wanted.items:
        folder = stores.existing_package(data_dir, item.connection_id, item.run_id, item.task_id)
        try:
            package = task_package.read(folder)
        except task_package.PackageError as e:
            problem = (
                "Its package is not on this installation."
                if not folder.is_dir()
                else f"Its package cannot be read: {e}."
            )
            checks.append(PackageCheck(id=item.id, problem=problem))
            continue
        checks.append(
            PackageCheck(
                id=item.id,
                result_fingerprint=task_package.result_hash(package.columns, package.rows),
                content_fingerprint=task_package.content_hash(package),
                tables=[TableStateView(**t.model_dump()) for t in package.tables],
            )
        )
    return CheckResult(checks=checks)


def _archive(data_dir: Path, wanted: ArchiveRequest) -> bytes:
    """The packages asked for, as one zip archive: each as its folder, with a list of them at the top.

    Every package is checked before it is copied, and its files are copied as
    they are on disk. A folder is named from its task's title, made safe for a
    file name, and the start of the task's id.

    For a frozen version (a manifest is given) nothing is left out: every
    package must be readable and its result must have the hash the version
    recorded, or the archive is refused. A version with a task missing or
    altered is not that version. Its folders are numbered in the version's order.
    """
    version = wanted.manifest is not None
    strict = wanted.strict or version
    listed: list[dict[str, Any]] = []
    left_out: list[dict[str, str]] = []
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as archive:
        for place, item in enumerate(wanted.items, 1):
            folder = stores.existing_package(data_dir, item.connection_id, item.run_id, item.task_id)
            try:
                package = task_package.read(folder)
            except task_package.PackageError as e:
                if strict:
                    if not folder.is_dir():
                        raise Problem(404, "no_package", "This task's package is not on this installation.") from e
                    raise Problem(409, "package_unreadable", f"This task's package cannot be read: {e}.") from e
                log.error("the package of task %s was left out of an archive: %s", item.id, e)
                left_out.append({"task": str(item.id), "reason": "Its package could not be read."})
                continue
            result, content = (
                task_package.result_hash(package.columns, package.rows),
                task_package.content_hash(package),
            )
            if item.expected is not None and content != item.expected:
                log.error("the package of task %s is not as a version recorded it", item.id)
                raise Problem(409, "package_changed", "A task's package is not as this version recorded it.")
            name = f"{task_package.slug(package.title)}-{str(item.id)[:8]}"
            if version:
                name = f"{place:03d}-{name}"
            for file in task_package.FILES:
                archive.writestr(f"{name}/{file}", (folder / file).read_bytes())
            entry: dict[str, Any] = {
                "folder": name,
                "task": str(item.id),
                "title": package.title,
                "shape": package.shape,
            }
            if version:
                entry |= {"place": place, "revision": item.revision, "content_sha256": content, "result_sha256": result}
            listed.append(entry | {"snapshot": package.snapshot})
        about = (
            "Task packages of Graph Task Factory. Each folder is one task: its question, reference SQL, "
            "expected result and evidence. They hold values from the database the tasks were made from."
        )
        if wanted.manifest is not None:
            index = {"about": about, "format": task_package.FORMAT} | wanted.manifest | {"tasks": listed}
            archive.writestr("version.json", json.dumps(index, indent=1) + "\n")
        else:
            index = {"about": about, "format": task_package.FORMAT, "tasks": listed, "left_out": left_out}
            archive.writestr("tasks.json", json.dumps(index, indent=1) + "\n")
    return held.getvalue()


def _export(data_dir: Path, opened: OpenStores, wanted: ExportRequest) -> bytes:
    """A frozen version as benchmark-style records, in one zip archive.

    Nothing is left out of a version: every package must be readable and as
    the version recorded it, or the export is refused. The tables are
    described from the graph named, when there is one that can be read; when
    there is not, the export says so and is still made.
    """
    try:
        choices = export_records.Choices(wanted.format, wanted.sql, wanted.results, wanted.db_id)
    except export_records.ExportError as e:
        raise Problem(422, "invalid_export", str(e)) from e
    items = []
    for item in wanted.items:
        folder = stores.existing_package(data_dir, item.connection_id, item.run_id, item.task_id)
        try:
            package = task_package.read(folder)
        except task_package.PackageError as e:
            if not folder.is_dir():
                raise Problem(404, "no_package", "A task's package is not on this installation.") from e
            log.error("the package of task %s could not be read for an export: %s", item.id, e)
            raise Problem(409, "package_unreadable", "A task's package cannot be read.") from e
        if item.expected is not None and task_package.content_hash(package) != item.expected:
            log.error("the package of task %s is not as a version recorded it", item.id)
            raise Problem(409, "package_changed", "A task's package is not as this version recorded it.")
        named = f"{item.id}-r{item.revision}" if item.revision is not None else str(item.id)
        items.append(export_records.Item(package, named, item.revision))
    schema, source = None, dict(wanted.source)
    connection_id = wanted.items[0].connection_id
    if wanted.build_id is None:
        source["tables_described"] = "No: the connection has no graph now."
    else:
        tables = [t.name for item in items for t in item.package.tables]
        try:
            schema = opened.ask(
                connection_id, wanted.build_id, lambda store: schema_of(store, tables, wanted.hide_personal_names)
            )
            source["tables_described"] = "Yes, from the connection's graph as it is now."
        except Problem as e:
            # The tasks are whole without it; an export is not withheld for a graph that is gone.
            log.error("an export has no description of its tables: %s", e.code)
            source["tables_described"] = "No: the connection's graph could not be read."
    return export_records.archive(export_records.files(items, choices, source, wanted.made_at, schema))


def _homes(store: GraphStore, text: str) -> list[ValueHomeView]:
    return [
        ValueHomeView(table=h.table, column=h.column, stored=h.stored, rows=h.rows, role=h.role)
        for h in store.find_value(text)
    ]


def _search(store: GraphStore, query: str) -> SearchResult:
    exact = _homes(store, query)
    typed = query.strip().casefold()
    # The store's search takes plain words only; whatever else was typed is dropped, never passed on.
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1]
    similar = []
    for text in store.search_values(words, limit=SIMILAR * 2):
        if text == typed:
            continue
        similar.append(SearchHit(value=text, homes=_homes(store, text)))
        if len(similar) == SIMILAR:
            break
    return SearchResult(query=query, exact=exact, similar=similar)


def _allowed(request: Request, authorization: Annotated[str, Header()] = "") -> None:
    """Refuse a request that does not carry the token. Runs before a store is looked for, so that a
    request that is refused opens nothing."""
    token = request.app.state.settings.token
    given = authorization.removeprefix("Bearer ").strip()
    # Compared in constant time; and with no token set, nothing matches.
    if not token or not hmac.compare_digest(given.encode(), token.encode()):
        raise Problem(401, "not_allowed", "The reader does not know who is asking.")


# Declared here, not inside `create_app`: the framework reads these annotations by name.
Name = Annotated[str, Query(min_length=1, max_length=512)]
_BASE = "/v1/stores/{connection_id}/{build_id}"


def create_app(settings: ReaderSettings | None = None) -> FastAPI:
    """The reader. With no argument, settings come from the environment."""
    from_environment = settings is None
    settings = settings or ReaderSettings.from_env(os.environ)
    keep_queries_out_of_the_access_log()
    if settings.environment == PRODUCTION:
        try:
            refuse_if_unsafe(READER, settings.environment, reader_findings(settings.data_dir, settings.token))
        except UnsafeConfiguration as unsafe:
            if not from_environment:
                raise
            # Said plainly and without a traceback: this is the person's to mend, not a fault in the program.
            print(unsafe, file=sys.stderr)
            raise SystemExit(1) from None
    elif from_environment:
        log.warning(DEVELOPMENT_NOTICE)
    # Every route but health refuses a request without the token, before anything else is done for it.
    app = FastAPI(title="Graph Task Factory reader", openapi_url=None, docs_url=None, redoc_url=None)
    opened = OpenStores(settings.data_dir, settings.open_stores)
    app.state.settings, app.state.stores = settings, opened
    if not settings.token:
        log.warning("%s is not set: every request will be refused", TOKEN_ENV)

    @app.exception_handler(Problem)
    async def _problem(_request: Request, problem: Problem) -> JSONResponse:
        return JSONResponse(
            status_code=problem.status, content={"error": {"code": problem.code, "message": problem.message}}
        )

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, error: Exception) -> JSONResponse:
        log.error("Unexpected failure on %s", request.url.path, exc_info=error)
        return JSONResponse(
            status_code=500, content={"error": {"code": "internal_error", "message": "The reader failed to answer."}}
        )

    guarded = [Depends(_allowed)]

    @app.get("/health")
    def health() -> dict[str, Any]:
        """Whether the reader is up and can see where graphs are kept. Needs no token and names nothing."""
        return {"status": "ok", "data_directory": settings.data_dir.is_dir(), "open_stores": len(opened.open_now)}

    @app.get(f"{_BASE}/tables", response_model=TableList, dependencies=guarded)
    def tables(connection_id: uuid.UUID, build_id: uuid.UUID) -> TableList:
        return opened.ask(connection_id, build_id, _tables)

    @app.get(f"{_BASE}/table", response_model=TableView, dependencies=guarded)
    def table(connection_id: uuid.UUID, build_id: uuid.UUID, name: Name) -> TableView:
        return opened.ask(connection_id, build_id, lambda store: _table(store, name))

    @app.get(f"{_BASE}/values", response_model=ValuePage, dependencies=guarded)
    def values(
        connection_id: uuid.UUID,
        build_id: uuid.UUID,
        table: Name,
        column: Name,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = PAGE,
    ) -> ValuePage:
        return opened.ask(connection_id, build_id, lambda store: _values(store, table, column, offset, limit))

    @app.get(f"{_BASE}/joins", response_model=JoinList, dependencies=guarded)
    def joins(
        connection_id: uuid.UUID, build_id: uuid.UUID, table: Annotated[str | None, Query(max_length=512)] = None
    ) -> JoinList:
        return opened.ask(connection_id, build_id, lambda store: _joins(store, table))

    @app.get(f"{_BASE}/search", response_model=SearchResult, dependencies=guarded)
    def search(
        connection_id: uuid.UUID, build_id: uuid.UUID, q: Annotated[str, Query(min_length=1, max_length=200)]
    ) -> SearchResult:
        return opened.ask(connection_id, build_id, lambda store: _search(store, q))

    @app.get(f"{_BASE}/state", response_model=GraphStateView, dependencies=guarded)
    def state(
        connection_id: uuid.UUID,
        build_id: uuid.UUID,
        table: Annotated[list[str], Query(min_length=1, max_length=MAX_STATE_TABLES)],
    ) -> GraphStateView:
        return opened.ask(connection_id, build_id, lambda store: _state(store, table))

    @app.get("/v1/packages/{connection_id}/{run_id}/{task_id}", response_model=PackageView, dependencies=guarded)
    def package(
        connection_id: uuid.UUID,
        run_id: uuid.UUID,
        task_id: uuid.UUID,
        rows: Annotated[int, Query(ge=0, le=MAX_RESULT_ROWS)] = 200,
    ) -> PackageView:
        # No store is opened for this: a package is plain files.
        return _package(settings.data_dir, connection_id, run_id, task_id, rows)

    @app.post("/v1/packages/check", response_model=CheckResult, dependencies=guarded)
    def check(wanted: CheckRequest) -> CheckResult:
        return _check(settings.data_dir, wanted)

    @app.post("/v1/archives", dependencies=guarded)
    def archive(wanted: ArchiveRequest) -> Response:
        # Plain files again: no store is opened.
        return Response(content=_archive(settings.data_dir, wanted), media_type="application/zip")

    @app.post("/v1/exports", dependencies=guarded)
    def export(wanted: ExportRequest) -> Response:
        return Response(content=_export(settings.data_dir, opened, wanted), media_type="application/zip")

    return app
