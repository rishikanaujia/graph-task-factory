"""The job that builds a graph: what it hands the engine, what it keeps on disk, and every way it can end."""

from __future__ import annotations

import logging
import os
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds, decisions, workspace_settings
from graph_task_factory.dal.models import Connection, GraphBuild
from graph_task_factory.engine.errors import ConnectorError, Failure, GraphError
from graph_task_factory.engine.graph import BuildOptions, BuildProgress, BuildReport, GraphStore
from graph_task_factory.engine.graph.decisions import Note, pair
from graph_task_factory.engine.graph.store import GraphCounts
from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.utils import sealing
from graph_task_factory.utils.addresses import AllowedHosts
from graph_task_factory.utils.personal_data import PersonalDataSettings
from graph_task_factory.workers import builds as job
from graph_task_factory.workers import stores
from graph_task_factory.workers.builds import run_build, run_removals
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.tests.conftest import KEYS, NOW, PASSWORD

PATIENCE = builds.BuildPatience()
SCOPE = ["orders", "customers"]
STAGES = ("reading the schema", "reading tables", "writing the graph", "finding joins", "finishing")


def resolve(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


class Source:
    """Stands in for a connection to the customer's database: remembers the settings it was opened with."""

    def __init__(self) -> None:
        self.opened: list[ConnectionSettings] = []
        self.closed = 0

    def __call__(self, settings: ConnectionSettings) -> Source:
        self.opened.append(settings)
        return self

    def __enter__(self) -> Source:
        return self

    def __exit__(self, *_: object) -> None:
        self.closed += 1


class Engine:
    """Stands in for the engine's build: reports progress, writes a small folder, and can be told to misbehave."""

    def __init__(self, fails: Exception | None = None, during: Callable[[str], None] | None = None) -> None:
        self.fails, self.during = fails, during
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        connector: Any,
        path: Path,
        source_id: str,
        options: BuildOptions,
        progress: Callable[[BuildProgress], None],
    ) -> BuildReport:
        self.calls.append({"connector": connector, "path": path, "source_id": source_id, "options": options})
        for stage in STAGES:
            if self.during is not None:
                self.during(stage)
            progress(BuildProgress(stage, 0, 2 if stage == "reading tables" else 0))
            if stage == "reading tables":
                progress(BuildProgress(stage, 1, 2))
                progress(BuildProgress(stage, 2, 2))
            if stage == "writing the graph":
                if self.fails is not None:
                    raise self.fails
                path.mkdir()
                (path / "graph.data").write_text("a store")
        return BuildReport(
            path=path,
            counts=GraphCounts(tables=2, columns=11, declared_joins=1, values=40),
            snapshot="s-1234567",
            read_seconds=0.5,
            write_seconds=0.25,
            disk_bytes=7,
            replaced=False,
            queries=12,
            roles={"category": 4, "identifier": 2},
            caps_reached=("the cap of 5,000 queries to the source",),
        )


@pytest.fixture
def settings(tmp_path: Path) -> WorkerSettings:
    return WorkerSettings(database_url="unused", secrets_private_key=KEYS[1], data_dir=tmp_path / "data")


@pytest.fixture
def queued(db: Session, make_connection: Callable[..., Connection]) -> Callable[..., GraphBuild]:
    """Queue a build of a connection: a new connection, or another build of the one given."""

    def make(connection: Connection | None = None, at: datetime = NOW, **changes: object) -> GraphBuild:
        connection = connection or make_connection(**changes)
        build = builds.start(db, connection.id, SCOPE, None, at, PATIENCE)
        db.commit()
        return build

    return make


def run(
    factory: sessionmaker[Session], build: GraphBuild, settings: WorkerSettings, engine: Engine, **more: Any
) -> bool:
    options = {
        "build_fn": engine,
        "open_connector": Source(),
        "resolve": resolve,
        "now": lambda: NOW,
        "beat_seconds": None,
    }
    return run_build(factory, build.id, settings, **(options | more))


def folders(settings: WorkerSettings, connection_id: uuid.UUID) -> list[str]:
    folder = stores.connection_dir(settings.data_dir, connection_id)
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def test_a_build_makes_the_connections_graph_in_a_folder_of_its_own(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """The engine gets the checked address, the opened password and the scope; its store and report are kept."""
    build, engine, source = queued(), Engine(), Source()
    assert run(session_factory, build, settings, engine, open_connector=source) is True

    (opened,) = source.opened
    assert opened.host == "93.184.216.34" and opened.password.get_secret_value() == PASSWORD
    assert source.closed == 1, "the connection to the customer's database is closed when the build ends"
    (call,) = engine.calls
    assert call["options"].scope == ("customers", "orders")
    assert call["source_id"] == str(build.connection_id)
    assert call["path"] == settings.data_dir / "stores" / str(build.connection_id) / str(build.id)
    assert (call["path"] / "graph.data").read_text() == "a store"
    for folder in (settings.data_dir / "stores", call["path"].parent):
        assert folder.stat().st_mode & 0o777 == 0o700, "only this service's account can read customer values"

    db.refresh(build)
    assert (build.status, build.snapshot, build.outcome, build.finished_at) == ("succeeded", "s-1234567", None, NOW)
    assert build.report["counts"] == {
        "tables": 2,
        "columns": 11,
        "declared_joins": 1,
        "values": 40,
        "value_edges": 0,
        "indexed_columns": 0,
        "inferred_joins": 0,
    }
    assert build.report["roles"] == {"category": 4, "identifier": 2} and build.report["queries"] == 12
    assert build.report["caps_reached"] == ["the cap of 5,000 queries to the source"]
    assert "path" not in build.report and str(settings.data_dir) not in str(build.report)
    assert builds.current(db, [build.connection_id])[build.connection_id].id == build.id


def test_what_people_decided_reaches_the_engine_and_what_was_applied_is_kept(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """Each kind of decision is handed to the engine as it takes them, and the build keeps the snapshot it applied."""
    build = queued()
    connection_id = build.connection_id
    orders, customers = ("orders", "customer_id"), ("customers", "customer_id")
    decisions.decide_join(db, connection_id, orders, customers, "rejected", None, NOW)
    decisions.decide_join(db, connection_id, ("orders", "region"), ("regions", "region"), "confirmed", None, NOW)
    decisions.decide_join(db, connection_id, ("orders", "status"), ("returns", "status"), "added", None, NOW)
    decisions.decide_column(db, connection_id, ("orders", "comment"), "excluded", None, NOW)
    decisions.decide_column(db, connection_id, ("customers", "email"), "included", None, NOW)
    decisions.decide_column(db, connection_id, ("customers", "nickname"), "marked", None, NOW)
    decisions.write_note(db, connection_id, "orders", "", "One row for each order line.", None, "ada@example.com", NOW)
    db.commit()
    as_it_stood = decisions.snapshot(db, connection_id)

    engine = Engine()
    assert run(session_factory, build, settings, engine) is True
    handed = engine.calls[0]["options"].decisions
    assert handed.rejected_joins == {pair(orders, customers)}
    assert handed.confirmed_joins == {pair(("orders", "region"), ("regions", "region"))}
    assert handed.added_joins == {pair(("orders", "status"), ("returns", "status"))}
    assert handed.excluded_columns == {("orders", "comment")}
    assert handed.included_columns == {("customers", "email")}
    assert handed.marked_columns == {("customers", "nickname")}
    assert handed.notes == (Note(table="orders", text="One row for each order line.", author="ada@example.com"),)

    db.refresh(build)
    assert build.decisions == as_it_stood
    assert decisions.waiting(decisions.snapshot(db, connection_id), build.decisions) == 0
    # A decision made after the build was taken up is for the next one.
    decisions.decide_column(db, connection_id, ("orders", "status"), "excluded", None, NOW)
    db.commit()
    assert decisions.waiting(decisions.snapshot(db, connection_id), build.decisions) == 1


def test_a_build_with_nothing_decided_hands_the_engine_no_decisions_and_keeps_an_empty_snapshot(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """Empty, not missing: a later decision is then counted against a build that is known to have applied none."""
    build, engine = queued(), Engine()
    run(session_factory, build, settings, engine)
    handed = engine.calls[0]["options"].decisions
    assert (handed.rejected_joins, handed.excluded_columns, handed.notes) == (frozenset(), frozenset(), ())
    db.refresh(build)
    assert build.decisions == {"joins": [], "columns": [], "descriptions": [], "notes": []}


def test_a_build_uses_the_workspaces_personal_data_settings_and_records_which(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """With nothing chosen, the engine's defaults. With an owner's choice, that; and the build keeps what it used."""
    first, engine = queued(), Engine()
    run(session_factory, first, settings, engine)
    used = engine.calls[0]["options"]
    assert (used.detect_personal_data, used.personal_data_by_values, used.personal_data_join_keys) == (True, True, True)
    assert used.personal_data_words == PersonalDataSettings().name_words
    db.refresh(first)
    assert first.report["personal_data_settings"] == PersonalDataSettings().as_data()

    connection = db.get(Connection, first.connection_id)
    chosen = PersonalDataSettings(
        detect=False, name_words=("nickname",), by_values=False, hide_names=True, join_keys=False
    )
    workspace_settings.set_personal_data(db, connection.workspace_id, chosen, None, NOW)
    db.commit()
    second = queued(connection, NOW + timedelta(seconds=60))
    run(session_factory, second, settings, engine)
    used = engine.calls[1]["options"]
    assert (used.detect_personal_data, used.personal_data_by_values, used.personal_data_join_keys) == (
        False,
        False,
        False,
    )
    assert used.personal_data_words == ("nickname",)
    db.refresh(second)
    assert second.report["personal_data_settings"] == chosen.as_data()


def test_progress_is_written_as_the_build_goes_but_not_at_every_step(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    queued: Callable[..., GraphBuild],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each new stage is written when it starts; steps within a stage, at most once a second."""
    build = queued()
    seen: list[tuple[str, int, int]] = []

    def look(stage: str) -> None:
        with session_factory() as other:
            row = other.get(GraphBuild, build.id)
            seen.append((row.stage, row.done, row.total))

    written = []
    real = builds.heard
    monkeypatch.setattr(builds, "heard", lambda *a, **k: (written.append(k), real(*a, **k))[1])
    assert run(session_factory, build, settings, Engine(during=look)) is True
    # What a reader saw as each stage began: the stage before it, as it was last written.
    assert seen == [
        ("", 0, 0),
        ("reading the schema", 0, 0),
        ("reading tables", 0, 2),
        ("writing the graph", 0, 0),
        ("finding joins", 0, 0),
    ]
    assert [w["stage"] for w in written] == list(STAGES), "the two steps inside a stage came within the same second"


def test_a_build_asked_to_stop_stops_at_its_next_step_and_leaves_the_old_graph(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """Cancelled while reading tables: the engine is stopped, nothing is written, the earlier graph stays current."""
    first = queued()
    run(session_factory, first, settings, Engine())
    second = queued(db.get(Connection, first.connection_id), NOW + timedelta(seconds=60))

    def cancel(stage: str) -> None:
        if stage == "reading tables":
            with session_factory() as other:
                builds.cancel(other, other.get(GraphBuild, second.id), NOW)
                other.commit()

    assert run(session_factory, second, settings, Engine(during=cancel)) is True
    db.refresh(second)
    assert (second.status, second.outcome) == ("cancelled", builds.CANCELLED)
    # The write that recorded the new stage is the one that learned of the cancelling.
    assert "unchanged" in second.detail and second.stage == "reading tables"
    assert folders(settings, first.connection_id) == [str(first.id)]
    assert builds.current(db, [first.connection_id])[first.connection_id].id == first.id


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (ConnectorError("PostgreSQL: connection refused", Failure.NO_ANSWER), "no_answer"),
        (ConnectorError("PostgreSQL: password authentication failed", Failure.SIGN_IN_REFUSED), "sign_in_refused"),
        (GraphError("Not in the database: orders"), builds.GRAPH_ERROR),
    ],
)
def test_a_build_the_engine_could_not_do_fails_with_its_reason_and_changes_nothing(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    queued: Callable[..., GraphBuild],
    error: Exception,
    outcome: str,
) -> None:
    """The engine's own failures are recorded as they are said; the graph in use and its files are untouched."""
    first = queued()
    run(session_factory, first, settings, Engine())
    second = queued(db.get(Connection, first.connection_id), NOW + timedelta(seconds=60))
    assert run(session_factory, second, settings, Engine(fails=error)) is True
    db.refresh(second)
    assert (second.status, second.outcome, second.detail) == ("failed", outcome, str(error))
    assert second.snapshot is None and second.report is None
    assert folders(settings, first.connection_id) == [str(first.id)]
    assert builds.current(db, [first.connection_id])[first.connection_id].id == first.id


def test_an_address_or_a_password_that_cannot_be_used_ends_the_build_before_anything_connects(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """As for a test: a private address not named, or a password sealed with another key, and nothing is sent."""
    for changes, private_key, outcome in (
        ({"host": "10.1.2.3"}, KEYS[1], "address_not_allowed"),
        ({}, sealing.new_key_pair()[1], "secret_unreadable"),
    ):
        build, engine, source = queued(**changes), Engine(), Source()
        keyed = WorkerSettings("unused", private_key, AllowedHosts(), data_dir=settings.data_dir)
        assert run(session_factory, build, keyed, engine, open_connector=source) is True
        db.refresh(build)
        assert (build.status, build.outcome) == ("failed", outcome) and PASSWORD not in build.detail
        assert source.opened == [] and engine.calls == []
        assert folders(settings, build.connection_id) == []


def test_the_graph_before_is_kept_and_everything_older_or_left_behind_is_removed(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """After a third build: its store and the second's remain. The first, a killed build's work and stray files go."""
    first = queued()
    connection = db.get(Connection, first.connection_id)
    run(session_factory, first, settings, Engine())
    second = queued(connection, NOW + timedelta(seconds=60))
    run(session_factory, second, settings, Engine())
    assert folders(settings, connection.id) == sorted([str(first.id), str(second.id)])

    here = stores.connection_dir(settings.data_dir, connection.id)
    (here / f"{uuid.uuid4()}.building-4242").mkdir()
    (here / str(uuid.uuid4())).mkdir()
    (here / "stray.txt").write_text("left by something")
    third = queued(connection, NOW + timedelta(seconds=120))
    run(session_factory, third, settings, Engine())
    assert folders(settings, connection.id) == sorted([str(second.id), str(third.id)])
    assert builds.current(db, [connection.id])[connection.id].id == third.id


def test_a_build_given_up_on_while_it_ran_writes_nothing_and_keeps_no_store(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """Declared dead mid-way and replaced: it is stopped at its next step; its result is dropped, its folder removed."""
    build = queued()

    def replaced(stage: str) -> None:
        if stage == "finding joins":
            with session_factory() as other:
                builds.start(other, build.connection_id, SCOPE, None, NOW + timedelta(seconds=500), PATIENCE)
                other.commit()

    assert run(session_factory, build, settings, Engine(during=replaced)) is False
    db.refresh(build)
    assert (build.status, build.outcome) == ("failed", builds.BUILDER_STOPPED)
    assert folders(settings, build.connection_id) == []
    assert builds.current(db, [build.connection_id]) == {}


def test_a_failure_nobody_foresaw_ends_the_build_with_a_fixed_sentence(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    queued: Callable[..., GraphBuild],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An exception out of the engine: the build fails, and its text is neither stored nor logged."""
    build = queued()
    caplog.set_level(logging.INFO)
    assert run(session_factory, build, settings, Engine(fails=RuntimeError(f"exploded holding {PASSWORD}"))) is True
    db.refresh(build)
    assert (build.status, build.outcome) == ("failed", builds.UNEXPECTED)
    assert build.detail == "The build failed in a way that was not expected. The details are in the builder's log."
    assert "RuntimeError" in caplog.text and PASSWORD not in caplog.text and "exploded" not in caplog.text


def test_a_builder_with_nowhere_to_keep_a_graph_says_so(
    db: Session, session_factory: sessionmaker[Session], queued: Callable[..., GraphBuild]
) -> None:
    """No data directory: the build fails with that reason, and the engine is never called."""
    build, engine = queued(), Engine()
    assert run(session_factory, build, WorkerSettings("unused", KEYS[1]), engine) is True
    db.refresh(build)
    assert (build.status, build.outcome) == ("failed", builds.UNEXPECTED) and "GTF_DATA_DIR" in build.detail
    assert engine.calls == []


def test_the_same_build_delivered_twice_or_cancelled_while_queued_is_built_once_or_not_at_all(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """A second delivery finds nothing to claim. A build cancelled before a builder took it is never started."""
    build, engine = queued(), Engine()
    assert run(session_factory, build, settings, engine) is True
    assert run(session_factory, build, settings, engine) is False
    assert len(engine.calls) == 1

    waiting = queued()
    builds.cancel(db, waiting, NOW)
    db.commit()
    assert run(session_factory, waiting, settings, engine) is False
    assert len(engine.calls) == 1 and folders(settings, waiting.connection_id) == []


def test_a_running_build_is_marked_as_heard_from_until_it_is_no_longer_the_builders(
    db: Session, session_factory: sessionmaker[Session], queued: Callable[..., GraphBuild]
) -> None:
    """The heartbeat marks the record every beat, whatever the engine is doing, and stops once the build has ended."""
    build = builds.claim(db, queued().id, NOW)
    db.commit()
    marks: list[datetime] = []
    ended = threading.Event()

    def clock() -> datetime:
        marks.append(NOW + timedelta(seconds=15 * (len(marks) + 1)))
        if len(marks) == 3:
            # The build ends just before the third mark, which finds it is nobody's; the heartbeat then stops.
            with session_factory() as other:
                builds.finish(other, build, marks[-1], "succeeded")
                other.commit()
        return marks[-1]

    beating = threading.Thread(
        target=lambda: (job._beat(session_factory, build, threading.Event(), 0.01, clock), ended.set())
    )
    beating.start()
    assert ended.wait(timeout=10), "the heartbeat did not stop"
    beating.join()
    db.refresh(build)
    assert len(marks) == 3 and build.heard_at == marks[1], "two marks were written; the third found the build ended"


def test_a_deleted_connections_files_are_removed_and_then_its_record(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., GraphBuild]
) -> None:
    """The folder goes, then the row. A removal with no folder is completed too; other connections are untouched."""
    gone, kept = queued(), queued(name="Other")
    for build in (gone, kept):
        run(session_factory, build, settings, Engine())
    never_built = uuid.uuid4()
    for connection_id in (gone.connection_id, never_built):
        builds.request_removal(db, connection_id, NOW)
    db.delete(db.get(Connection, gone.connection_id))
    db.commit()

    assert run_removals(session_factory, settings) == 2
    assert not stores.connection_dir(settings.data_dir, gone.connection_id).exists()
    assert folders(settings, kept.connection_id) == [str(kept.id)]
    assert builds.pending_removals(db) == []
    assert run_removals(session_factory, settings) == 0


def test_nothing_outside_the_data_directory_is_ever_removed(tmp_path: Path) -> None:
    """A path that is not inside the stores folder, or is the folder itself, is refused, not removed."""
    data = tmp_path / "data"
    inside = stores.store_path(data, uuid.uuid4(), uuid.uuid4())
    inside.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    for path in (outside, data / "stores", data / "stores" / ".." / ".." / "elsewhere"):
        with pytest.raises(ValueError, match="is not inside"):
            stores._remove(path, data / "stores")
    assert outside.is_dir() and inside.is_dir()
    stores._remove(inside, data / "stores")
    assert not inside.exists()
    # A link inside a store's folder that points outside: the link goes, what it points at stays.
    (outside / "kept.txt").write_text("not ours")
    link = inside.parent / "link"
    link.symlink_to(outside)
    stores._remove(link, data / "stores")
    assert not link.is_symlink() and (outside / "kept.txt").read_text() == "not ours"
    with pytest.raises(stores.NoDataDirectory):
        stores.store_path(None, uuid.uuid4(), uuid.uuid4())


@pytest.mark.skipif(os.environ.get("GTF_POSTGRES_TESTS") != "1", reason="set GTF_POSTGRES_TESTS=1 to run")
def test_live_a_real_database_is_built_into_a_store_that_opens(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    make_connection: Callable[..., Connection],
) -> None:
    """Nothing replaced: a sealed password, PostgreSQL connected to, the engine's own build, and a store read back."""
    import psycopg
    from psycopg import sql

    host = os.environ.get("GTF_POSTGRES_HOST", "127.0.0.1")
    owner = {
        "host": host,
        "port": int(os.environ.get("GTF_POSTGRES_PORT", "5432")),
        "dbname": os.environ.get("GTF_POSTGRES_DATABASE", ""),
        "user": os.environ.get("GTF_POSTGRES_USER", ""),
        "password": os.environ.get("GTF_POSTGRES_PASSWORD", ""),
    }
    schema = f"gtf_build_test_{os.getpid()}"
    name = sql.Identifier(schema)
    with psycopg.connect(**owner, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(name))
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(name))
        conn.execute(sql.SQL("CREATE TABLE {}.regions (code text PRIMARY KEY, region text)").format(name))
        conn.execute(
            sql.SQL("CREATE TABLE {s}.shops (id int PRIMARY KEY, code text REFERENCES {s}.regions)").format(s=name)
        )
        conn.execute(sql.SQL("CREATE TABLE {}.not_chosen (id int)").format(name))
        conn.execute(sql.SQL("INSERT INTO {}.regions VALUES ('N', 'North'), ('S', 'South')").format(name))
        conn.execute(sql.SQL("INSERT INTO {}.shops VALUES (1, 'N'), (2, 'S'), (3, 'N')").format(name))
    try:
        connection = make_connection(
            host=host,
            port=owner["port"],
            database=owner["dbname"],
            schema_name=schema,
            account=owner["user"],
            encrypted=os.environ.get("GTF_POSTGRES_TLS") == "1",
        )
        connection.sealed_password = sealing.seal(KEYS[0], str(connection.id), owner["password"])
        build = builds.start(db, connection.id, ["regions", "shops"], None, NOW, PATIENCE)
        db.commit()
        named = WorkerSettings(
            "unused", KEYS[1], AllowedHosts.parse(f"{host}, 127.0.0.0/8, ::1"), data_dir=settings.data_dir
        )
        assert run_build(session_factory, build.id, named, now=lambda: NOW, beat_seconds=None) is True
        db.refresh(build)
        assert build.status == "succeeded", build.detail
        assert build.report["counts"]["tables"] == 2 and build.snapshot.startswith("s-")
        with GraphStore.open(stores.connection_dir(settings.data_dir, connection.id) / str(build.id)) as store:
            assert sorted(t.name for t in store.read_schema().tables) == ["regions", "shops"]
            assert store.source()["id"] == str(connection.id)
    finally:
        with psycopg.connect(**owner, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(name))
