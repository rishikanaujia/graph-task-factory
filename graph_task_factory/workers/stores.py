"""Where graph stores and task packages are on disk, and removing the ones no longer wanted.

    <data directory>/stores/<connection id>/<build id>
    <data directory>/packages/<connection id>/<run id>/<task id>
    <data directory>/packages/<connection id>/<edit id>/<task id>     a revision a person's edit made

Every id is a UUID the application made. A package's folder is not named from
its task's title, as the command line's is: a model wrote the title. No name a person typed is ever part
of a path, and every path is checked to lie inside the data directory before
anything is removed.

The files are customer data: values copied from a connected database. The
folders are made readable by this service's account only.
"""

from __future__ import annotations

import re
import shutil
import uuid
from pathlib import Path

_STORES = "stores"
_PACKAGES = "packages"
# Owner only: stores hold values from customers' databases.
_MODE = 0o700


class NoDataDirectory(Exception):
    """This worker was given no data directory, so it can neither build nor remove a graph."""


def _root(data_dir: Path | None) -> Path:
    if data_dir is None:
        raise NoDataDirectory("GTF_DATA_DIR is not set")
    return data_dir / _STORES


def _packages(data_dir: Path | None) -> Path:
    if data_dir is None:
        raise NoDataDirectory("GTF_DATA_DIR is not set")
    return data_dir / _PACKAGES


def existing_store(data_dir: Path | None, connection_id: uuid.UUID, build_id: uuid.UUID) -> Path:
    """Where a build's store is, for reading. Makes nothing."""
    return connection_dir(data_dir, connection_id) / str(build_id)


def package_location(connection_id: uuid.UUID, run_id: uuid.UUID, task_id: uuid.UUID) -> str:
    """A package's place under the data directory, as a task's record keeps it."""
    return f"{_PACKAGES}/{connection_id}/{run_id}/{task_id}"


def existing_package(data_dir: Path | None, connection_id: uuid.UUID, run_id: uuid.UUID, task_id: uuid.UUID) -> Path:
    """Where a task's package is, for reading. Makes nothing and removes nothing."""
    return _packages(data_dir) / str(connection_id) / str(run_id) / str(task_id)


_ID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_LOCATION = re.compile(rf"{_PACKAGES}/({_ID})/({_ID})/({_ID})")


def package_at(data_dir: Path | None, location: str) -> Path | None:
    """Where the package a record names is, for reading; None when the record is not three ids under the
    packages folder. A path is made from ids and never from the text itself."""
    found = _LOCATION.fullmatch(location)
    if found is None:
        return None
    connection_id, run_id, task_id = (uuid.UUID(part) for part in found.groups())
    return existing_package(data_dir, connection_id, run_id, task_id)


def package_path(data_dir: Path | None, connection_id: uuid.UUID, run_id: uuid.UUID, task_id: uuid.UUID) -> Path:
    """Where a task's package goes: a folder that does not exist, under folders readable by this account only.

    Whatever is already there is removed first. It can only be what an
    interrupted attempt at this task left: the task was not decided, or it
    would not be worked again.
    """
    root = _packages(data_dir)
    folder = root / str(connection_id) / str(run_id)
    folder.mkdir(mode=_MODE, parents=True, exist_ok=True)
    for made in (root, folder.parent, folder):
        made.chmod(_MODE)
    path = folder / str(task_id)
    _remove(path, root)
    return path


def remove_package(data_dir: Path | None, connection_id: uuid.UUID, run_id: uuid.UUID, task_id: uuid.UUID) -> None:
    """Remove one package that no record names: written for an edit that then made no revision."""
    root = _packages(data_dir)
    _remove(root / str(connection_id) / str(run_id) / str(task_id), root)


def connection_dir(data_dir: Path | None, connection_id: uuid.UUID) -> Path:
    return _root(data_dir) / str(connection_id)


def store_path(data_dir: Path | None, connection_id: uuid.UUID, build_id: uuid.UUID) -> Path:
    """Where a build's store goes. Its parent folders are made, readable by this account only."""
    folder = connection_dir(data_dir, connection_id)
    folder.mkdir(mode=_MODE, parents=True, exist_ok=True)
    # mkdir's mode is cut down by the process's umask and is not applied to a folder that exists.
    for made in (_root(data_dir), folder):
        made.chmod(_MODE)
    return folder / str(build_id)


def _remove(path: Path, root: Path) -> None:
    """Remove a folder or a file, having checked that it is inside `root` and is not `root` itself.

    A link is removed as a link and never followed: the folder it lies in is
    resolved, not the entry, so a link that points outside the data directory
    cannot take a removal there.
    """
    target, inside = path.parent.resolve() / path.name, root.resolve()
    if target == inside or not target.is_relative_to(inside) or path.name in ("", ".", ".."):
        raise ValueError(f"{path} is not inside {root}")
    if target.is_symlink() or target.is_file():
        target.unlink(missing_ok=True)
    else:
        shutil.rmtree(target, ignore_errors=True)


def prune(data_dir: Path | None, connection_id: uuid.UUID, keep: set[uuid.UUID]) -> list[str]:
    """Remove every folder of a connection but the stores of the builds in `keep`. Returns what was removed.

    That takes the stores of older builds and whatever a failed or killed
    build left behind, the engine's half-written work folders among them.
    """
    folder = connection_dir(data_dir, connection_id)
    kept = {str(k) for k in keep}
    removed = []
    for entry in sorted(folder.iterdir()) if folder.is_dir() else []:
        if entry.name not in kept:
            _remove(entry, _root(data_dir))
            removed.append(entry.name)
    return removed


def remove_connection(data_dir: Path | None, connection_id: uuid.UUID) -> None:
    """Remove everything kept for a connection: its graphs and its tasks' packages.

    Nothing there is not an error: it is the state wanted.
    """
    _remove(connection_dir(data_dir, connection_id), _root(data_dir))
    _remove(_packages(data_dir) / str(connection_id), _packages(data_dir))


def remove_store(data_dir: Path | None, connection_id: uuid.UUID, build_id: uuid.UUID) -> None:
    """Remove one build's store, if it is there."""
    _remove(connection_dir(data_dir, connection_id) / str(build_id), _root(data_dir))
