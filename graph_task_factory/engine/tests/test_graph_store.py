"""The graph store: what is written is what is read, and a store has one writer."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import relate

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import GraphError
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.graph import store as store_module
from graph_task_factory.engine.models import (
    ColumnInfo,
    ConnectionSettings,
    DatabaseType,
    DataType,
    ForeignKey,
    SchemaInfo,
    TableInfo,
)


@pytest.fixture
def shop_schema(shop_settings: ConnectionSettings) -> SchemaInfo:
    with connect(shop_settings) as connector:
        return connector.read_schema()


def _column(name: str, position: int) -> ColumnInfo:
    return ColumnInfo(name=name, data_type=DataType.TEXT, native_type="text", nullable=True, position=position)


def test_a_schema_written_is_read_back_unchanged(tmp_path: Path, shop_schema: SchemaInfo) -> None:
    """Tables, a view, columns in order, a composite primary key, foreign keys and counts all survive."""
    with GraphStore.create(tmp_path / "g") as store:
        store.write_schema(shop_schema, "shop")
    with GraphStore.open(tmp_path / "g") as store:
        assert store.read_schema() == shop_schema
        assert store.counts() == store_module.GraphCounts(tables=4, columns=18, declared_joins=2)
        assert store.source()["id"] == "shop"


def test_unknown_counts_and_odd_names_survive(tmp_path: Path) -> None:
    """A view with no row count, an estimated count, and names with dots, quotes and spaces."""
    schema = SchemaInfo(
        database_type=DatabaseType.MYSQL,
        database="dw",
        tables=(
            TableInfo(name="a.b", is_view=True, columns=(_column("x'y", 1), _column('say "hi"', 2)), row_count=None),
            TableInfo(
                name="plain table",
                is_view=False,
                columns=(_column("x'y", 1),),
                row_count=0,
                row_count_exact=False,
            ),
        ),
    )
    with GraphStore.create(tmp_path / "g") as store:
        store.write_schema(schema, "dw")
    with GraphStore.open(tmp_path / "g") as store:
        assert store.read_schema() == schema


def test_a_foreign_key_over_several_columns_keeps_its_pairs_in_order(tmp_path: Path) -> None:
    """A two-column key is two JOINS edges and comes back as one key with both pairs in order."""
    parent = TableInfo(name="parent", is_view=False, columns=(_column("a", 1), _column("b", 2)), primary_key=("a", "b"))
    child = TableInfo(
        name="child",
        is_view=False,
        columns=(_column("pa", 1), _column("pb", 2), _column("other", 3)),
        foreign_keys=(
            ForeignKey(columns=("pb", "pa"), referenced_table="parent", referenced_columns=("b", "a")),
            ForeignKey(columns=("other",), referenced_table="parent", referenced_columns=("a",)),
        ),
    )
    schema = SchemaInfo(database_type=DatabaseType.SQLITE, database="x", tables=(child, parent))
    with GraphStore.create(tmp_path / "g") as store:
        store.write_schema(schema, "x")
        assert store.counts().declared_joins == 3
    with GraphStore.open(tmp_path / "g") as store:
        assert store.read_schema() == schema


def test_a_schema_larger_than_one_batch_is_written_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With a batch of 3, 10 tables of 7 columns still all arrive."""
    monkeypatch.setattr(store_module, "BATCH", 3)
    tables = tuple(
        TableInfo(name=f"t{i:02d}", is_view=False, columns=tuple(_column(f"c{j}", j + 1) for j in range(7)))
        for i in range(10)
    )
    schema = SchemaInfo(database_type=DatabaseType.SQLITE, database="x", tables=tables)
    with GraphStore.create(tmp_path / "g") as store:
        store.write_schema(schema, "x")
    with GraphStore.open(tmp_path / "g") as store:
        assert store.counts().columns == 70
        assert store.read_schema() == schema


def test_a_store_is_written_once(tmp_path: Path, shop_schema: SchemaInfo) -> None:
    """A second schema cannot be written into a store, and a store cannot be created over another."""
    with GraphStore.create(tmp_path / "g") as store:
        store.write_schema(shop_schema, "shop")
        with pytest.raises(GraphError, match="already holds a schema"):
            store.write_schema(shop_schema, "again")
    with pytest.raises(GraphError, match="already exists"):
        GraphStore.create(tmp_path / "g")


def test_a_failed_write_leaves_nothing_in_the_store(tmp_path: Path, shop_schema: SchemaInfo) -> None:
    """Two tables with the same name break the write part-way: the store then holds no schema at all."""
    broken = shop_schema.model_copy(update={"tables": shop_schema.tables + (shop_schema.tables[0],)})
    with GraphStore.create(tmp_path / "g") as store:
        with pytest.raises(GraphError):
            store.write_schema(broken, "shop")
        assert store._run("MATCH (n) RETURN count(n) AS n")[0]["n"] == 0


def test_a_store_opened_to_read_cannot_be_written(tmp_path: Path, shop_schema: SchemaInfo) -> None:
    """Our own check refuses a write, and so does Relate itself underneath it."""
    with GraphStore.create(tmp_path / "g") as store:
        store.write_schema(shop_schema, "shop")
    with GraphStore.open(tmp_path / "g") as store:
        with pytest.raises(GraphError, match="read-only"):
            store.write_schema(shop_schema, "shop")
        with pytest.raises(GraphError, match="(?i)read-only|write"):
            store._run("CREATE (:Table {name: 'sneaked in'})")
        assert store.counts().tables == 4


def test_opening_a_path_with_no_store_fails_and_creates_nothing(tmp_path: Path) -> None:
    """A reader never makes a store appear."""
    with pytest.raises(GraphError, match="No graph store"):
        GraphStore.open(tmp_path / "absent")
    assert not (tmp_path / "absent").exists()


def test_a_store_of_another_format_is_refused(
    tmp_path: Path, shop_schema: SchemaInfo, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store written in one format is not half-read by code that expects the next; nor is an empty store."""
    with GraphStore.create(tmp_path / "g") as store:
        store.write_schema(shop_schema, "shop")
    GraphStore.create(tmp_path / "empty").close()
    with pytest.raises(GraphError, match="no source"):
        GraphStore.open(tmp_path / "empty")
    monkeypatch.setattr(store_module, "FORMAT", store_module.FORMAT + 1)
    with pytest.raises(GraphError, match="is not a format"):
        GraphStore.open(tmp_path / "g")


def test_a_closed_store_refuses_work(tmp_path: Path, shop_schema: SchemaInfo) -> None:
    """After close, a read is an error; closing twice is harmless."""
    store = GraphStore.create(tmp_path / "g")
    store.write_schema(shop_schema, "shop")
    store.close()
    store.close()
    with pytest.raises(GraphError, match="closed"):
        store.counts()


def test_a_second_process_cannot_write_but_can_read_beside_the_writer(tmp_path: Path, shop_schema: SchemaInfo) -> None:
    """What the design rests on: Relate gives a store one writing process, and readers work beside it."""
    path = tmp_path / "g"
    with GraphStore.create(path) as store:
        store.write_schema(shop_schema, "shop")
        script = (
            "import relate, sys\n"
            f"path = {str(path)!r}\n"
            "try:\n    relate.connect(path)\n    print('second writer opened')\n"
            "except relate.Error as e:\n    print('second writer refused:', 'locked' in str(e))\n"
            "from graph_task_factory.engine.graph import GraphStore\n"
            "from pathlib import Path\n"
            "with GraphStore.open(Path(path)) as g:\n    print('reader sees', g.counts().tables, 'tables')\n"
        )
        # The script is the fixed text above, run with this interpreter.
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-c", script], capture_output=True, text=True, timeout=60, check=False
        )
    assert result.stdout.splitlines() == ["second writer refused: True", "reader sees 4 tables"], result.stderr


def test_values_are_never_put_into_query_text(tmp_path: Path) -> None:
    """A table name that is itself Cypher is stored as a name, and runs nothing."""
    name = "x'}) DETACH DELETE s //"
    schema = SchemaInfo(
        database_type=DatabaseType.SQLITE,
        database="x",
        tables=(TableInfo(name=name, is_view=False, columns=()),),
    )
    with GraphStore.create(tmp_path / "g") as store:
        store.write_schema(schema, "x")
    with GraphStore.open(tmp_path / "g") as store:
        assert [t.name for t in store.read_schema().tables] == [name]
    assert isinstance(relate.__version__, str)
