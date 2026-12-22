"""The job that builds a connection's graph (docs/platform/P3.md).

Given a build's id, it claims the build, checks the connection's address and
opens its password as a connection test does, and has the engine build the
graph of the build's scope into a folder of its own. While the engine works:

- the engine's progress is written to the record, at most once a second, and
  the same write reads whether cancelling was asked for, in which case the
  build is stopped;
- a thread marks the record as heard from every few seconds, whatever the
  engine is doing. Writing the store is one long step with no progress in it
  (9 seconds for the development database), so progress alone would leave a
  healthy build looking dead.

People's decisions about the graph (`dal/decisions.py`) are read when the build
is taken up and handed to the engine, and what was applied is kept with the
build.

When the engine has finished, one write marks the build succeeded, which is
also what makes it the connection's graph. Only then are older stores removed,
keeping the one before, so that nothing still reading it loses its files.

No transaction on the platform database is open while the build runs. Whatever
goes wrong, the build ends with a reason, and the graph that was in use stays
in use.
"""

from __future__ import annotations

import logging
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds, decisions, workspace_settings
from graph_task_factory.dal.models import Connection, GraphBuild
from graph_task_factory.engine.connectors import Connector, connect
from graph_task_factory.engine.errors import BuildStopped, ConnectorError, GraphError
from graph_task_factory.engine.graph import BuildOptions, BuildProgress, BuildReport, build_graph
from graph_task_factory.engine.graph.decisions import Decisions, Note, pair
from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.utils.addresses import Resolver
from graph_task_factory.utils.personal_data import PersonalDataSettings
from graph_task_factory.workers import stores
from graph_task_factory.workers.connecting import CannotConnect, connection_settings
from graph_task_factory.workers.settings import WorkerSettings

log = logging.getLogger(__name__)

# Seconds between two marks that a build is still at work. Eight of them fit in
# the two minutes a silent build is believed for.
BEAT_SECONDS = 15.0
# The least seconds between two writes of progress. The engine reports far more
# often than a person can read: 1,843 times in 27 seconds on the development database.
PROGRESS_SECONDS = 1.0

Build = Callable[..., BuildReport]


def _now() -> datetime:
    return datetime.now(UTC)


def report_as_data(report: BuildReport) -> dict[str, Any]:
    """What the engine reported, as it is stored. The store's path is left out: it is this installation's business."""
    data = asdict(report)
    del data["path"]
    return data


def as_decisions(taken: dict[str, Any]) -> Decisions:
    """A snapshot of people's decisions (`dal.decisions.snapshot`) as the engine takes them."""
    joins: dict[str, set] = {"confirmed": set(), "rejected": set(), "added": set()}
    for a_table, a_column, b_table, b_column, decision in taken.get("joins", []):
        joins[decision].add(pair((a_table, a_column), (b_table, b_column)))
    columns: dict[str, set] = {"excluded": set(), "included": set(), "marked": set()}
    for table, column, decision in taken.get("columns", []):
        columns[decision].add((table, column))
    return Decisions(
        confirmed_joins=frozenset(joins["confirmed"]),
        rejected_joins=frozenset(joins["rejected"]),
        added_joins=frozenset(joins["added"]),
        excluded_columns=frozenset(columns["excluded"]),
        included_columns=frozenset(columns["included"]),
        marked_columns=frozenset(columns["marked"]),
        notes=tuple(Note(table=t, column=c, text=text, author=author) for t, c, text, author in taken.get("notes", [])),
        rejected_descriptions=frozenset(
            ((table, code), (table, description))
            for table, code, description, decision in taken.get("descriptions", [])
            if decision == "rejected"
        ),
    )


def _beat(
    session_factory: sessionmaker[Session],
    build: GraphBuild,
    stop: threading.Event,
    every: float,
    now: Callable[[], datetime],
) -> None:
    """Mark the build as heard from until told to stop. Runs in a thread of its own, with sessions of its own."""
    while not stop.wait(every):
        try:
            with session_factory() as db:
                still_ours = builds.heard(db, build, now())
                db.commit()
            if still_ours is None:
                return
        except Exception as e:
            # A mark that could not be written is tried again at the next beat.
            # If none gets through, the build is rightly read as silent.
            log.warning("graph build %s: could not mark it as heard from (%s)", build.id, type(e).__name__)


class _Watcher:
    """The engine's progress function: writes where the build is, and stops it when cancelling was asked for."""

    def __init__(self, session_factory: sessionmaker[Session], build: GraphBuild, now: Callable[[], datetime]) -> None:
        self._sessions, self._build, self._now = session_factory, build, now
        self._last_write = 0.0
        self._last_stage = ""

    def __call__(self, progress: BuildProgress) -> None:
        clock = time.monotonic()
        # A new stage is always written; steps within one, at most once a second.
        if progress.stage == self._last_stage and clock - self._last_write < PROGRESS_SECONDS:
            return
        self._last_write, self._last_stage = clock, progress.stage
        with self._sessions() as db:
            asked_to_stop = builds.heard(
                db, self._build, self._now(), stage=progress.stage, done=progress.done, total=progress.total
            )
            db.commit()
        if asked_to_stop is None:
            raise BuildStopped("The build was given up on while it ran")
        if asked_to_stop:
            raise BuildStopped("Cancelled")


def _carry_out(
    connection: Connection,
    build: GraphBuild,
    path: Path,
    settings: WorkerSettings,
    watcher: _Watcher,
    build_fn: Build,
    open_connector: Callable[[ConnectionSettings], Connector],
    resolve: Resolver | None,
    decided: dict[str, Any],
    personal: PersonalDataSettings,
) -> tuple[str, dict[str, Any]]:
    """Build one graph. Returns the status to record and the columns that go with it."""
    try:
        source = connection_settings(connection, settings, resolve)
    except CannotConnect as e:
        return "failed", {"outcome": e.outcome, "detail": e.detail}
    try:
        with open_connector(source) as connector:
            options = BuildOptions(
                scope=tuple(build.scope),
                decisions=as_decisions(decided),
                detect_personal_data=personal.detect,
                personal_data_words=personal.name_words,
                personal_data_by_values=personal.by_values,
                personal_data_join_keys=personal.join_keys,
            )
            report = build_fn(connector, path, str(connection.id), options, progress=watcher)
    except BuildStopped as e:
        return "cancelled", {"outcome": builds.CANCELLED, "detail": f"{e}. The graph that was in use is unchanged."}
    except ConnectorError as e:
        return "failed", {"outcome": e.kind.value, "detail": str(e)}
    except GraphError as e:
        # A table of the scope that is no longer in the database, for one.
        return "failed", {"outcome": builds.GRAPH_ERROR, "detail": str(e)}
    return "succeeded", {
        "snapshot": report.snapshot,
        # With the workspace's settings the build used, so that a page can say whether they have changed since.
        "report": report_as_data(report) | {"personal_data_settings": personal.as_data()},
        "stage": "",
        "detail": "",
        # What was applied, kept so that decisions made since can be counted against it.
        "decisions": decided,
    }


def run_build(
    session_factory: sessionmaker[Session],
    build_id: uuid.UUID,
    settings: WorkerSettings,
    *,
    build_fn: Build = build_graph,
    open_connector: Callable[[ConnectionSettings], Connector] = connect,
    resolve: Resolver | None = None,
    now: Callable[[], datetime] = _now,
    beat_seconds: float | None = BEAT_SECONDS,
) -> bool:
    """Carry out one queued build. True when how it ended was written; False when it was not this run's to do.

    `build_fn`, `open_connector`, `resolve` and `now` are replaced in tests; `beat_seconds=None`
    runs without the thread, for tests whose sessions share one connection.
    """
    with session_factory() as db:
        build = builds.claim(db, build_id, now())
        connection = db.get(Connection, build.connection_id) if build is not None else None
        # The graph in use before this build, which is kept on disk when this one replaces it.
        previous = builds.current(db, [connection.id]).get(connection.id) if connection is not None else None
        # What people have decided, as it stands now. A decision made after this is for the next build.
        decided = decisions.snapshot(db, connection.id) if connection is not None else {}
        # And how the workspace has personal data recognised, likewise as it stands now.
        personal = (
            workspace_settings.personal_data(db, connection.workspace_id)
            if connection is not None
            else PersonalDataSettings()
        )
        db.commit()
    if build is None or connection is None:
        log.info("graph build %s: not there to take", build_id)
        return False

    stop = threading.Event()
    beating = None
    if beat_seconds is not None:
        beating = threading.Thread(
            target=_beat, args=(session_factory, build, stop, beat_seconds, now), name="build-heartbeat", daemon=True
        )
        beating.start()
    path: Path | None = None
    try:
        path = stores.store_path(settings.data_dir, connection.id, build.id)
        status, found = _carry_out(
            connection,
            build,
            path,
            settings,
            _Watcher(session_factory, build, now),
            build_fn,
            open_connector,
            resolve,
            decided,
            personal,
        )
    except stores.NoDataDirectory as e:
        status, found = (
            "failed",
            {"outcome": builds.UNEXPECTED, "detail": f"This builder has nowhere to keep a graph: {e}."},
        )
    except Exception as e:
        # As for a connection test: where it happened is logged, the exception's own text is not.
        where = "".join(traceback.format_tb(e.__traceback__))
        log.error("graph build %s failed unexpectedly: %s\n%s", build_id, type(e).__name__, where)
        status = "failed"
        found = {
            "outcome": builds.UNEXPECTED,
            "detail": "The build failed in a way that was not expected. The details are in the builder's log.",
        }
    finally:
        stop.set()
        if beating is not None:
            beating.join(timeout=5)

    with session_factory() as db:
        written = builds.finish(db, build, now(), status, **found)
        db.commit()
    succeeded = written and status == "succeeded"
    if path is not None and not succeeded:
        # A store that did not become the connection's graph is nobody's: remove it now.
        # (The engine removes its own work when it fails; this is for a result that came too late.)
        stores.remove_store(settings.data_dir, connection.id, build.id)
    elif succeeded:
        keep = {build.id} | ({previous.id} if previous else set())
        removed = stores.prune(settings.data_dir, connection.id, keep)
        if removed:
            log.info("graph build %s: removed %d older folders", build_id, len(removed))
    log.info("graph build %s: %s%s", build_id, found.get("outcome") or status, "" if written else " (no longer wanted)")
    return written


def run_removals(session_factory: sessionmaker[Session], settings: WorkerSettings) -> int:
    """Remove the graph files of every deleted connection still recorded as having some. Returns how many.

    The files go first and the record after, so that a removal interrupted
    half-way is found again and finished.
    """
    with session_factory() as db:
        waiting = builds.pending_removals(db)
    for connection_id in waiting:
        with session_factory() as db:
            # Not while one of its builds is still writing there: the connection is gone, so there is none.
            still_there = db.scalar(select(Connection.id).where(Connection.id == connection_id))
            if still_there is None:
                stores.remove_connection(settings.data_dir, connection_id)
            builds.removal_done(db, connection_id)
            db.commit()
        log.info("removed the graph files of deleted connection %s", connection_id)
    return len(waiting)
