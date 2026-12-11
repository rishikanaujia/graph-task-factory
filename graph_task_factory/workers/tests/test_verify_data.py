"""The check that an installation's data is whole: what the database names is on disk, reads, and is as frozen."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds
from graph_task_factory.dal.models import AuditEntry, TaskRevision
from graph_task_factory.engine.tests.conftest import sales_paths  # noqa: F401
from graph_task_factory.workers import stores, verify_data
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.tests.conftest import NOW
from graph_task_factory.workers.tests.test_evaluations import ready, settings  # noqa: F401

# The fixtures are the evaluation tests' own, imported and then named as arguments.
# ruff: noqa: F811


@pytest.fixture
def built(db: Session, ready: SimpleNamespace) -> SimpleNamespace:
    """The evaluation tests' installation, with its graph recorded as the connection's: a build that succeeded."""
    build = builds.start(db, ready.connection.id, ["orders"], None, NOW, builds.BuildPatience())
    claimed = builds.claim(db, build.id, NOW)
    builds.finish(db, claimed, NOW, "succeeded", snapshot="s-1", report={}, decisions={})
    db.commit()
    ready.store = stores.existing_store(ready.folders[0].parents[3], ready.connection.id, ready.build_id)
    ready.store.rename(ready.store.with_name(str(build.id)))
    ready.store = ready.store.with_name(str(build.id))
    ready.build = build
    return ready


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    return {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_whole_installation_passes_and_the_check_writes_nothing(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, built: SimpleNamespace
) -> None:
    """One graph, three revisions, three frozen tasks: all there. No file is touched and no record is added."""
    before, entries = snapshot(settings.data_dir), db.query(AuditEntry).count()
    report = verify_data.verify(session_factory, settings.data_dir)
    assert (report.graphs, report.revisions, report.frozen, report.problems) == (1, 3, 3, [])
    assert report.whole and report.lines() == [
        "Looked at 1 graph, 3 task revisions and 3 tasks of frozen versions.",
        "Everything the platform database names is there and reads.",
    ]
    assert snapshot(settings.data_dir) == before and db.query(AuditEntry).count() == entries


def test_a_missing_graph_and_one_that_is_not_a_graph_are_each_named_by_their_ids(
    session_factory: sessionmaker[Session], settings: WorkerSettings, built: SimpleNamespace
) -> None:
    """The store's folder gone: said, with what to do. An empty folder in its place: said as not a graph."""
    shutil.rmtree(built.store)
    (found,) = verify_data.verify(session_factory, settings.data_dir).problems
    assert found == (
        f"The graph of connection {built.connection.id} (build {built.build.id}) is not on disk. "
        "Build the connection's graph again."
    )
    built.store.mkdir()
    (broken,) = verify_data.verify(session_factory, settings.data_dir).problems
    assert broken.endswith("is on disk and cannot be opened as a graph. Build it again.")
    assert str(settings.data_dir) not in broken


def test_a_missing_package_and_an_altered_one_are_found_and_nothing_of_a_package_is_quoted(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, built: SimpleNamespace
) -> None:
    """One package's folder removed, another's question rewritten: the first is said once as missing, the second
    as not as its version recorded it, by ids and places only."""
    shutil.rmtree(built.folders[0])
    (built.folders[1] / "question.md").write_text("How many secret things are there?\n")
    report = verify_data.verify(session_factory, settings.data_dir)
    revisions = {r.package: r for r in db.query(TaskRevision)}
    gone = next(
        r for location, r in revisions.items() if stores.package_at(settings.data_dir, location) == built.folders[0]
    )
    assert report.problems == [
        f"The package of task {gone.task_id}, revision 1, is missing or cannot be read.",
        f"Task 2 of version 1 of set {built.version.set_id} is not as the version recorded it: "
        "its question, SQL or result has been altered since it was frozen.",
    ]
    said = "\n".join(report.lines())
    assert "2 things are not as the database says:" in said and "secret" not in said
    assert not report.whole


def test_the_command_exits_0_when_whole_1_when_not_and_2_when_it_cannot_look(
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    built: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Whole: 0. A package gone: 1, with what was found. No folder named: 2, and nothing is looked at."""
    monkeypatch.setattr(verify_data, "make_engine", lambda _url: SimpleNamespace(dispose=lambda: None))
    monkeypatch.setattr(verify_data, "make_session_factory", lambda _engine: session_factory)
    env = {"GTF_DATABASE_URL": "postgresql+psycopg://unused", "GTF_DATA_DIR": str(settings.data_dir)}
    assert verify_data.main(env) == 0
    assert "Everything the platform database names is there and reads." in capsys.readouterr().out
    shutil.rmtree(built.folders[2])
    assert verify_data.main(env) == 1
    assert "1 thing is not as the database says:" in capsys.readouterr().out
    assert verify_data.main({"GTF_DATABASE_URL": "postgresql+psycopg://unused"}) == 2
    assert "Set GTF_DATA_DIR" in capsys.readouterr().err
