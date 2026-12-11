"""A graph build's life: started once, claimed once, heard from while it works, and never believed for ever."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal import builds
from graph_task_factory.dal.builds import AlreadyBuilding, BuildPatience
from graph_task_factory.dal.models import Connection, GraphBuild, StoreRemoval, Workspace

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PATIENCE = BuildPatience()
SCOPE = ["orders", "customers"]


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def connection(db: Session) -> Connection:
    workspace = Workspace(name="Analytics", created_at=NOW)
    db.add(workspace)
    db.flush()
    made = Connection(
        workspace_id=workspace.id,
        name="Warehouse",
        type="postgresql",
        host="db.example.com",
        port=5432,
        database="shop",
        account="reader",
        sealed_password=b"sealed",
        key_fingerprint="0123456789abcdef",
        created_at=NOW,
        changed_at=NOW,
    )
    db.add(made)
    db.commit()
    return made


def running(db: Session, connection: Connection, at: datetime = NOW) -> GraphBuild:
    build = builds.claim(db, builds.start(db, connection.id, SCOPE, None, at, PATIENCE).id, at)
    assert build is not None
    db.commit()
    return build


def test_a_build_copies_the_scope_and_a_connection_has_one_under_way(db: Session, connection: Connection) -> None:
    """The build keeps the scope it was asked for, sorted. A second while one is queued or running is refused."""
    build = builds.start(db, connection.id, SCOPE, None, NOW, PATIENCE)
    db.commit()
    assert (build.status, build.scope, build.stage, build.cancel_requested) == (
        "queued",
        ["customers", "orders"],
        "",
        False,
    )
    with pytest.raises(AlreadyBuilding):
        builds.start(db, connection.id, SCOPE, None, later(1), PATIENCE)
    # Waiting is not dying: a build queued for hours is still the connection's build.
    with pytest.raises(AlreadyBuilding):
        builds.start(db, connection.id, SCOPE, None, later(6 * 3600), PATIENCE)
    assert builds.as_read(build, later(6 * 3600), PATIENCE) == ("queued", None, "")
    db.add(GraphBuild(connection_id=connection.id, status="running", scope=[], requested_at=NOW))
    with pytest.raises(IntegrityError, match="uq_graph_builds_one_unfinished"):
        db.commit()
    db.rollback()


def test_a_build_is_claimed_once_and_its_progress_and_end_are_the_claimants(
    db: Session, connection: Connection
) -> None:
    """One claim wins. Progress and the result are written under that claim, and a result is written once."""
    queued = builds.start(db, connection.id, SCOPE, None, NOW, PATIENCE)
    db.commit()
    build = builds.claim(db, queued.id, later(1))
    assert build is not None and (build.status, build.claimed_at, build.heard_at) == ("running", later(1), later(1))
    assert builds.claim(db, queued.id, later(2)) is None

    assert builds.heard(db, build, later(5), stage="reading tables", done=3, total=97) is False
    db.commit()
    db.refresh(build)
    assert (build.stage, build.done, build.total, build.heard_at) == ("reading tables", 3, 97, later(5))

    assert builds.finish(db, build, later(30), "succeeded", snapshot="s-abc", report={"queries": 12})
    assert not builds.finish(db, build, later(31), "failed", outcome="other", detail="Too late.")
    assert builds.heard(db, build, later(32)) is None, "a finished build is nobody's to mark"
    db.commit()
    db.refresh(build)
    assert (build.status, build.snapshot, build.report, build.finished_at) == (
        "succeeded",
        "s-abc",
        {"queries": 12},
        later(30),
    )


def test_the_latest_build_that_succeeded_is_the_connections_graph(db: Session, connection: Connection) -> None:
    """Succeeding is the swap. A later build that fails, or is still running, leaves the graph where it was."""
    assert builds.current(db, [connection.id]) == {} and builds.latest(db, []) == {}
    first = running(db, connection)
    builds.finish(db, first, later(10), "succeeded", snapshot="s-1")
    second = running(db, connection, later(20))
    assert builds.current(db, [connection.id])[connection.id].id == first.id, "while the next one is being built"
    builds.finish(db, second, later(30), "failed", outcome="no_answer", detail="No answer.")
    assert builds.current(db, [connection.id])[connection.id].id == first.id, "after the next one failed"
    third = running(db, connection, later(40))
    builds.finish(db, third, later(50), "succeeded", snapshot="s-3")
    db.commit()
    assert builds.current(db, [connection.id])[connection.id].id == third.id
    assert builds.latest(db, [connection.id])[connection.id].id == third.id


def test_a_running_build_that_goes_silent_reads_as_failed_and_gives_way_to_the_next(
    db: Session, connection: Connection
) -> None:
    """Heard from, it is believed however long it runs. Silent for two minutes, it is failed without a sweep."""
    build = running(db, connection)
    builds.heard(db, build, later(3000))
    db.commit()
    db.refresh(build)
    assert builds.as_read(build, later(3100), PATIENCE)[0] == "running", "fifty minutes in and still heard from"
    assert builds.unfinished(build, later(3100), PATIENCE)
    status, outcome, detail = builds.as_read(build, later(3121), PATIENCE)
    assert (status, outcome) == ("failed", builds.BUILDER_STOPPED) and "build again" in detail
    assert build.status == "running", "reading it wrote nothing"

    fresh = builds.start(db, connection.id, SCOPE, None, later(3121), PATIENCE)
    db.commit()
    db.refresh(build)
    assert (build.status, build.outcome, build.finished_at) == ("failed", builds.BUILDER_STOPPED, later(3121))
    assert fresh.status == "queued"
    # The builder was only slow. Its marks and its result no longer count.
    assert builds.heard(db, build, later(3130)) is None
    assert not builds.finish(db, build, later(3131), "succeeded", snapshot="s-late")


def test_a_build_that_runs_past_the_longest_allowed_reads_as_failed_even_while_heard_from(
    db: Session, connection: Connection
) -> None:
    """Two hours is the end, whatever the builder says: a build that never finishes does not hold its place."""
    build = running(db, connection)
    builds.heard(db, build, later(7190))
    db.commit()
    db.refresh(build)
    assert builds.as_read(build, later(7199), PATIENCE)[0] == "running"
    status, outcome, detail = builds.as_read(build, later(7201), PATIENCE)
    assert (status, outcome) == ("failed", builds.TOOK_TOO_LONG) and "120 minutes" in detail


def test_cancelling_stops_a_queued_build_at_once_and_asks_a_running_one(db: Session, connection: Connection) -> None:
    """Queued: cancelled now, and no builder takes it. Running: marked, and told at its next sign of life."""
    queued = builds.start(db, connection.id, SCOPE, None, NOW, PATIENCE)
    builds.cancel(db, queued, later(1))
    db.commit()
    assert (queued.status, queued.outcome, queued.finished_at) == ("cancelled", builds.CANCELLED, later(1))
    assert builds.claim(db, queued.id, later(2)) is None

    build = running(db, connection, later(10))
    assert builds.heard(db, build, later(11)) is False
    builds.cancel(db, build, later(12))
    db.commit()
    assert (build.status, build.cancel_requested) == ("running", True)
    assert builds.heard(db, build, later(13)) is True
    assert builds.finish(db, build, later(14), "cancelled", outcome=builds.CANCELLED, detail="Cancelled.")
    # Cancelling what has ended changes nothing.
    builds.cancel(db, build, later(15))
    db.commit()
    assert (build.status, build.finished_at) == ("cancelled", later(14))


def test_a_build_that_was_never_handed_over_is_marked_failed(db: Session, connection: Connection) -> None:
    """When the job cannot be sent, the queued build is closed with that reason and another can be started."""
    build = builds.start(db, connection.id, SCOPE, None, NOW, PATIENCE)
    builds.fail_unstarted(db, build, NOW, builds.COULD_NOT_BE_QUEUED, "The job queue is not answering.")
    db.commit()
    db.refresh(build)
    assert (build.status, build.outcome) == ("failed", builds.COULD_NOT_BE_QUEUED)
    assert builds.queued_ids(db) == []
    again = builds.start(db, connection.id, SCOPE, None, later(1), PATIENCE)
    db.commit()
    assert builds.queued_ids(db) == [again.id]


def test_a_removal_is_recorded_once_and_outlives_the_connection(db: Session, connection: Connection) -> None:
    """The record holds the id alone, so it is still there when the connection and its builds are gone."""
    running(db, connection)
    builds.request_removal(db, connection.id, NOW)
    builds.request_removal(db, connection.id, later(5))
    db.delete(db.get(Workspace, connection.workspace_id))
    db.commit()
    assert db.scalars(select(GraphBuild)).all() == []
    assert builds.pending_removals(db) == [connection.id]
    assert db.scalars(select(StoreRemoval)).one().requested_at == NOW
    builds.removal_done(db, connection.id)
    db.commit()
    assert builds.pending_removals(db) == []


def test_patience_with_builds_comes_from_the_environment() -> None:
    """Seconds of silence and minutes in all; text that is not a number of at least 1 is refused by name."""
    assert BuildPatience.from_env({}) == BuildPatience()
    read = BuildPatience.from_env({"GTF_BUILD_SILENT_SECONDS": "45", "GTF_BUILD_MAX_MINUTES": " 30 "})
    assert (read.silent.total_seconds(), read.longest.total_seconds()) == (45, 1800)
    for name in ("GTF_BUILD_SILENT_SECONDS", "GTF_BUILD_MAX_MINUTES"):
        for bad in ("0", "soon", "-3"):
            with pytest.raises(ValueError, match=name):
                BuildPatience.from_env({name: bad})
