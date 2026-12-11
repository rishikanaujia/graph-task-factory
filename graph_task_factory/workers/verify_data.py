"""Check that an installation's data is whole: what the platform database names is on disk and reads
(docs/product/R7.md).

    python -m graph_task_factory.workers.verify_data

Run where the builder runs, with its environment: it needs the platform
database and the folder graphs and tasks are kept in. It is what a restore
ends with, and can be run at any time.

Three things are checked:

- every connection's graph, its latest build that succeeded, is on disk and
  opens as a graph built from that connection;
- every task revision's package is on disk and reads as a package;
- every task of every frozen version still has the content the version
  recorded when it was frozen.

**It writes nothing,** to the database or the folder. A graph is opened
read-only. **What it says names records by their ids and places, and quotes
nothing of a package or a graph:** both hold customer data.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds
from graph_task_factory.dal.db import DatabaseNotConfigured, make_engine, make_session_factory
from graph_task_factory.dal.models import Connection, TaskRevision, TaskSet, TaskSetVersion, TaskSetVersionItem
from graph_task_factory.engine.errors import GraphError
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.utils import task_package
from graph_task_factory.workers import stores
from graph_task_factory.workers.settings import DATA_DIR_ENV, SettingsError, WorkerSettings


@dataclass
class Report:
    """What was looked at, and everything that is not as the database says."""

    graphs: int = 0
    revisions: int = 0
    frozen: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def whole(self) -> bool:
        return not self.problems

    def lines(self) -> list[str]:
        looked = (
            f"Looked at {self.graphs} {'graph' if self.graphs == 1 else 'graphs'}, "
            f"{self.revisions} task {'revision' if self.revisions == 1 else 'revisions'} and "
            f"{self.frozen} {'task' if self.frozen == 1 else 'tasks'} of frozen versions."
        )
        if self.whole:
            return [looked, "Everything the platform database names is there and reads."]
        count = len(self.problems)
        return [looked, f"{count} {'thing is' if count == 1 else 'things are'} not as the database says:"] + [
            f"  - {problem}" for problem in self.problems
        ]


def _graphs(db: Session, data_dir: Path | None, report: Report) -> None:
    connections = list(db.scalars(select(Connection).order_by(Connection.id)))
    current = builds.current(db, [c.id for c in connections])
    for connection in connections:
        build = current.get(connection.id)
        if build is None:
            continue
        report.graphs += 1
        named = f"The graph of connection {connection.id} (build {build.id})"
        path = stores.existing_store(data_dir, connection.id, build.id)
        if not path.is_dir():
            report.problems.append(f"{named} is not on disk. Build the connection's graph again.")
            continue
        try:
            with GraphStore.open(path) as store:
                built_from = store.source()["id"]
        except GraphError:
            # What the error says can quote the store's path and what was found in it.
            report.problems.append(f"{named} is on disk and cannot be opened as a graph. Build it again.")
            continue
        if built_from != str(connection.id):
            report.problems.append(f"{named} was built from another connection. Build it again.")


def _package(data_dir: Path | None, location: str) -> task_package.TaskPackage | None:
    """The package a record names, or None when it is not there or does not read."""
    folder = stores.package_at(data_dir, location)
    if folder is None:
        return None
    try:
        return task_package.read(folder)
    except task_package.PackageError:
        return None


def _packages(db: Session, data_dir: Path | None, report: Report) -> dict[uuid.UUID, task_package.TaskPackage | None]:
    read: dict[uuid.UUID, task_package.TaskPackage | None] = {}
    for revision in db.scalars(select(TaskRevision).order_by(TaskRevision.task_id, TaskRevision.number)):
        report.revisions += 1
        read[revision.id] = _package(data_dir, revision.package)
        if read[revision.id] is None:
            report.problems.append(
                f"The package of task {revision.task_id}, revision {revision.number}, is missing or cannot be read."
            )
    return read


def _frozen(db: Session, read: Mapping[uuid.UUID, task_package.TaskPackage | None], report: Report) -> None:
    rows = db.execute(
        select(TaskSetVersionItem, TaskSetVersion.number, TaskSet.id)
        .join(TaskSetVersion, TaskSetVersion.id == TaskSetVersionItem.version_id)
        .join(TaskSet, TaskSet.id == TaskSetVersion.set_id)
        .order_by(TaskSet.id, TaskSetVersion.number, TaskSetVersionItem.place)
    )
    for item, number, set_id in rows:
        report.frozen += 1
        package = read.get(item.revision_id)
        # A package that is missing was said already, once, as its revision's.
        if package is not None and task_package.content_hash(package) != item.content_hash:
            report.problems.append(
                f"Task {item.place} of version {number} of set {set_id} is not as the version recorded it: "
                "its question, SQL or result has been altered since it was frozen."
            )


def verify(session_factory: sessionmaker[Session], data_dir: Path | None) -> Report:
    """Look at everything the platform database names on disk. Reads only. Raises `stores.NoDataDirectory`
    when there is no folder to look in."""
    report = Report()
    with session_factory() as db:
        _graphs(db, data_dir, report)
        _frozen(db, _packages(db, data_dir, report), report)
        db.rollback()
    return report


def main(env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    try:
        settings = WorkerSettings.from_env(env)
        if settings.data_dir is None:
            raise SettingsError(f"Set {DATA_DIR_ENV} to the folder graphs and tasks are kept in")
        engine = make_engine(settings.database_url)
    except (SettingsError, DatabaseNotConfigured) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    try:
        report = verify(make_session_factory(engine), settings.data_dir)
    except SQLAlchemyError as e:
        # The driver's text can repeat the database's address, which holds its password.
        print(f"error: the platform database refused or could not be reached ({type(e).__name__})", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    print("\n".join(report.lines()))
    return 0 if report.whole else 1


if __name__ == "__main__":
    sys.exit(main())
