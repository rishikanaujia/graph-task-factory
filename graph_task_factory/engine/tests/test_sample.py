"""The sample shipped in `examples/`: the made-up shop as SQLite, and its graph, already built.

The README sends a newcomer to these two first, so they must stay a pair: the
store opens from a fresh copy, read-only, names the sample as its source, and is
the graph a build of the sample makes today.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import GraphStore, build_graph
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "examples" / "shop.sqlite"
STORE = ROOT / "examples" / "shop.store"


def test_the_shipped_store_opens_from_a_copy_and_answers(tmp_path: Path) -> None:
    """A copy of the store, as a clone would have it, opens read-only and finds a stored value where it lives."""
    copy = tmp_path / "shop.store"
    shutil.copytree(STORE, copy)
    with GraphStore.open(copy) as store:
        assert store.source()["database"] == "examples/shop.sqlite"
        assert [(home.table, home.column) for home in store.find_value("Gold")] == [("customers", "loyalty_tier")]
        assert store.joins(table="orders")


def test_the_shipped_store_is_the_graph_of_the_shipped_sample(tmp_path: Path) -> None:
    """A build of the sample today gives the store's snapshot and counts: neither was changed without the other."""
    settings = ConnectionSettings(type=DatabaseType.SQLITE, database=str(SAMPLE))
    with connect(settings) as connector:
        report = build_graph(connector, tmp_path / "rebuilt", "examples/shop.sqlite")
    with GraphStore.open(report.path) as rebuilt, GraphStore.open(STORE) as shipped:
        assert rebuilt.source()["snapshot"] == shipped.source()["snapshot"]
        assert rebuilt.counts() == shipped.counts()
