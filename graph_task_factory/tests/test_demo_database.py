"""The demo database that Docker Compose's demo profile starts (docs/product/R12.md).

Its account for connections may only read. The test runs only when GTF_POSTGRES_TESTS=1, with the connection
from GTF_POSTGRES_HOST, GTF_POSTGRES_PORT, GTF_POSTGRES_DATABASE, GTF_POSTGRES_USER and GTF_POSTGRES_PASSWORD,
as the PostgreSQL connector's tests do. It makes a schema and an account of its own and drops both.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import uuid
from pathlib import Path
from types import ModuleType

import pytest

live = pytest.mark.skipif(os.environ.get("GTF_POSTGRES_TESTS") != "1", reason="set GTF_POSTGRES_TESTS=1 to run")

DEV_TOOLS = Path(__file__).resolve().parents[2] / "dev_tools"


def _seed_module() -> ModuleType:
    """`dev_tools/seed_postgres.py`, which imports `shop_data` from its own folder."""
    sys.path.insert(0, str(DEV_TOOLS))
    try:
        spec = importlib.util.spec_from_file_location("seed_postgres", DEV_TOOLS / "seed_postgres.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(DEV_TOOLS))


def _connect(user: str, password: str):  # noqa: ANN202 - a psycopg connection
    import psycopg

    return psycopg.connect(
        host=os.environ.get("GTF_POSTGRES_HOST", "127.0.0.1"),
        port=int(os.environ.get("GTF_POSTGRES_PORT", "5432")),
        dbname=os.environ.get("GTF_POSTGRES_DATABASE", ""),
        user=user,
        password=password,
    )


@live
def test_the_reader_reads_every_table_and_can_change_nothing() -> None:
    """The account a demo connection uses can read every table and the view, and cannot create a table,
    insert a row or change one: a connection's test of it then says it cannot write."""
    import psycopg
    from psycopg import sql

    seed = _seed_module()
    schema = f"gtf_demo_{uuid.uuid4().hex[:8]}"
    reader = f"gtf_reader_{uuid.uuid4().hex[:8]}"
    password = uuid.uuid4().hex
    owner = _connect(os.environ.get("GTF_POSTGRES_USER", ""), os.environ.get("GTF_POSTGRES_PASSWORD", ""))
    owner.autocommit = False
    try:
        seed.seed(owner, schema, 200, reader, password)
        with _connect(reader, password) as conn, conn.cursor() as cur:
            s = sql.Identifier(schema)
            for table in ("orders", "order_lines", "products", "open_stores"):
                cur.execute(sql.SQL("SELECT count(*) FROM {}.{}").format(s, sql.Identifier(table)))
                assert cur.fetchone()[0] > 0
            conn.rollback()
            for change in (
                "CREATE TABLE {}.made_here (x integer)",
                "INSERT INTO {}.regions VALUES ('ZZ', 'Nowhere', 'Nowhere')",
                "UPDATE {}.products SET unit_price = 0",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    cur.execute(sql.SQL(change).format(s))
                conn.rollback()
        # Seeded again, the account is kept and reads the new schema with its new password.
        seed.seed(owner, schema, 200, reader, password + "x")
        with _connect(reader, password + "x") as conn, conn.cursor() as cur:
            cur.execute(sql.SQL("SELECT count(*) FROM {}.regions").format(sql.Identifier(schema)))
            assert cur.fetchone()[0] > 0
    finally:
        owner.rollback()
        with owner.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
            cur.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(reader)))
        owner.commit()
        owner.close()
