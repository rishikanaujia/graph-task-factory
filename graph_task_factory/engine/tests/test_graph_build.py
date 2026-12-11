"""Building a graph store: put in place only when whole."""

from __future__ import annotations

from pathlib import Path

import pytest

from graph_task_factory.engine import cli
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import BuildStopped, ConnectorError, GraphError
from graph_task_factory.engine.graph import BuildProgress, GraphStore, build_graph
from graph_task_factory.engine.graph import build as build_module
from graph_task_factory.engine.models import ConnectionSettings


def test_a_build_writes_a_store_that_matches_the_source(tmp_path: Path, shop_settings: ConnectionSettings) -> None:
    """The store holds the schema the connector read, and the report says what was written."""
    with connect(shop_settings) as connector:
        report = build_graph(connector, tmp_path / "graph", "shop")
        schema = connector.read_schema()
    assert (report.counts.tables, report.counts.columns, report.counts.declared_joins) == (4, 18, 2)
    assert report.replaced is False and report.disk_bytes > 0
    with GraphStore.open(tmp_path / "graph") as store:
        assert store.read_schema() == schema


def test_a_rebuild_replaces_the_store_and_leaves_no_work_folders(
    tmp_path: Path, shop_settings: ConnectionSettings
) -> None:
    """A second build swaps the new store in; nothing but the store is left beside it."""
    with connect(shop_settings) as connector:
        build_graph(connector, tmp_path / "graph", "first")
        report = build_graph(connector, tmp_path / "graph", "second")
    assert report.replaced is True
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("graph")) == ["graph"]
    with GraphStore.open(tmp_path / "graph") as store:
        assert store.source()["id"] == "second"


def test_a_build_that_fails_while_reading_leaves_the_old_store_in_use(
    tmp_path: Path, shop_settings: ConnectionSettings
) -> None:
    """The source cannot be read: the previous store is untouched and no work folder remains."""
    with connect(shop_settings) as connector:
        build_graph(connector, tmp_path / "graph", "good")
    closed = connect(shop_settings)
    closed.close()
    with pytest.raises(ConnectorError):
        build_graph(closed, tmp_path / "graph", "bad")
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("graph")) == ["graph"]
    with GraphStore.open(tmp_path / "graph") as store:
        assert store.source()["id"] == "good"


def test_a_build_that_fails_while_writing_leaves_the_old_store_in_use(
    tmp_path: Path, shop_settings: ConnectionSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write breaks part-way: the half-written store is removed and the previous one still opens."""
    with connect(shop_settings) as connector:
        build_graph(connector, tmp_path / "graph", "good")

        def broken(self: GraphStore, schema: object, source_id: str) -> None:
            raise GraphError("disk full")

        monkeypatch.setattr(GraphStore, "write_schema", broken)
        with pytest.raises(GraphError, match="disk full"):
            build_graph(connector, tmp_path / "graph", "bad")
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("graph")) == ["graph"]
    monkeypatch.undo()
    with GraphStore.open(tmp_path / "graph") as store:
        assert store.source()["id"] == "good"


def test_leftovers_of_a_killed_build_are_cleared(
    tmp_path: Path, shop_settings: ConnectionSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A build killed mid-way runs no clean-up. The next build with the same work folder clears it first."""
    monkeypatch.setattr(build_module.os, "getpid", lambda: 4242)
    stale = tmp_path / "graph.building-4242"
    stale.mkdir()
    (stale / "half-written").write_text("left by a killed process")
    with connect(shop_settings) as connector:
        build_graph(connector, tmp_path / "graph", "shop")
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("graph")) == ["graph"]


def test_a_build_says_where_it_has_got_to(tmp_path: Path, shop_settings: ConnectionSettings) -> None:
    """Every stage is reported once it starts, in order, and each table as it is finished."""
    seen: list[BuildProgress] = []
    with connect(shop_settings) as connector:
        build_graph(connector, tmp_path / "graph", "shop", progress=seen.append)
    stages = list(dict.fromkeys(p.stage for p in seen))
    assert stages == list(build_module.STAGES)
    tables = [(p.done, p.total) for p in seen if p.stage == build_module.READING_TABLES]
    assert tables == [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)]
    joins = [p for p in seen if p.stage == build_module.FINDING_JOINS]
    assert joins and all(0 <= p.done <= p.total for p in joins)
    assert [p.done for p in joins] == sorted(p.done for p in joins)
    assert seen[-1] == BuildProgress(build_module.FINISHING)


@pytest.mark.parametrize("stop_at", build_module.STAGES)
def test_a_build_stopped_at_any_stage_leaves_the_old_store_and_nothing_else(
    tmp_path: Path, shop_settings: ConnectionSettings, stop_at: str
) -> None:
    """Whatever the progress function raises ends the build: no work folder is left and the old store still opens."""

    def stop(progress: BuildProgress) -> None:
        if progress.stage == stop_at:
            raise BuildStopped("stopped by the person watching")

    with connect(shop_settings) as connector:
        build_graph(connector, tmp_path / "graph", "good")
        with pytest.raises(BuildStopped, match="stopped by the person watching"):
            build_graph(connector, tmp_path / "graph", "stopped", progress=stop)
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("graph")) == ["graph"]
    with GraphStore.open(tmp_path / "graph") as store:
        assert store.source()["id"] == "good"


def test_a_build_stopped_between_tables_sends_the_source_nothing_more(
    tmp_path: Path, shop_settings: ConnectionSettings
) -> None:
    """Stopped after the second of four tables: the other two are never read, and no store is made."""
    with connect(shop_settings) as connector:
        whole = connector.queries_sent
        build_graph(connector, tmp_path / "whole", "shop")
        whole = connector.queries_sent - whole

        def stop(progress: BuildProgress) -> None:
            if progress.stage == build_module.READING_TABLES and progress.done == 2:
                raise BuildStopped

        before = connector.queries_sent
        with pytest.raises(BuildStopped):
            build_graph(connector, tmp_path / "graph", "stopped", progress=stop)
        assert connector.queries_sent - before < whole
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("graph")] == []


def test_the_command_line_shows_progress_only_to_a_terminal(
    shop_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Piped, a build prints its report and nothing else. On a terminal its stage is kept on one line of stderr."""
    argv = ["graph", "--type", "sqlite", "--database", str(shop_path), "--store", str(tmp_path / "graph")]
    assert cli.main(argv) == cli.EXIT_OK
    piped = capsys.readouterr()
    assert piped.err == "" and "Graph of sqlite database" in piped.out
    monkeypatch.setattr(cli.sys.stderr, "isatty", lambda: True)
    argv[-1] = str(tmp_path / "watched")
    assert cli.main(argv) == cli.EXIT_OK
    shown = capsys.readouterr()
    assert "reading tables 4 of 4" in shown.err and shown.err.endswith("finishing\n")

    # After the first line, which names the store's folder, the report is the same either way,
    # apart from the two figures that are measured afresh on each run.
    def report(out: str) -> list[str]:
        return [line for line in out.splitlines()[1:] if " s" not in line and "bytes" not in line]

    assert report(shown.out) == report(piped.out) and len(report(piped.out)) > 5


def test_the_graph_command_builds_and_reports(
    shop_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`graph` builds the store and prints what a reader finds in it; run again, it says it replaced one."""
    args = [
        "graph",
        "--type",
        "sqlite",
        "--database",
        str(shop_path),
        "--store",
        str(tmp_path / "g"),
        "--id",
        "shop",
    ]
    assert cli.main(args) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "4 tables and views, 18 columns, 2 declared joins" in out
    assert "Replaced" not in out
    assert cli.main(args) == cli.EXIT_OK
    assert "Replaced the store that was there." in capsys.readouterr().out
