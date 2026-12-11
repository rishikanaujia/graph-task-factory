"""Fill a PostgreSQL schema with a made-up retail database, for trying the engine on a second database type.

Unlike the development MySQL database, this one declares its keys, uses
PostgreSQL's own types (an enum, booleans, numerics, timestamps with a zone,
JSON) and has a view. Everything in it is generated here from a fixed seed, so
two runs give the same database and nothing in it is anybody's data. The rows
come from `shop_data.py`, which the SQLite sample is made from too.

This is the only tool in the repository that writes to a database, and it is
not part of the engine: it connects with the driver directly, as an account
that may create tables, and drops and recreates the schema it is given.

With --reader NAME it also makes, or keeps, an account that may only read the
schema, with its password from GTF_READER_PASSWORD: the demo database of
Docker Compose's demo profile is connected to as that account
(docs/product/R12.md), so that a connection's test of it says it cannot write.

    GTF_DB_PASSWORD="$(docker exec gtf-postgres printenv POSTGRES_PASSWORD)" \\
        uv run python dev_tools/seed_postgres.py --host 127.0.0.1 --port 5433 --database shop --user postgres
"""

from __future__ import annotations

import argparse
import os

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from shop_data import TABLES, generate

DDL = """
CREATE TYPE {s}.order_status AS ENUM ('placed', 'shipped', 'delivered', 'returned', 'cancelled');
CREATE TABLE {s}.regions (
    region_code text PRIMARY KEY, region_name text NOT NULL, country text NOT NULL);
CREATE TABLE {s}.stores (
    store_id integer PRIMARY KEY, store_name text NOT NULL, region_code text NOT NULL REFERENCES {s}.regions,
    format text NOT NULL, opened_on date NOT NULL, is_open boolean NOT NULL);
CREATE TABLE {s}.categories (
    category_id integer PRIMARY KEY, category_name text NOT NULL, department text NOT NULL);
CREATE TABLE {s}.suppliers (
    supplier_id integer PRIMARY KEY, supplier_name text NOT NULL, country text NOT NULL, tier char(1) NOT NULL);
CREATE TABLE {s}.products (
    product_id integer PRIMARY KEY, product_name text NOT NULL, category_id integer NOT NULL REFERENCES {s}.categories,
    supplier_id integer NOT NULL REFERENCES {s}.suppliers, unit_price numeric(10, 2) NOT NULL,
    is_discontinued boolean NOT NULL, attributes jsonb);
CREATE TABLE {s}.customers (
    customer_id integer PRIMARY KEY, full_name text NOT NULL, email text NOT NULL, segment text NOT NULL,
    region_code text NOT NULL REFERENCES {s}.regions, joined_on date NOT NULL, loyalty_tier text);
CREATE TABLE {s}.orders (
    order_id integer PRIMARY KEY, customer_id integer NOT NULL REFERENCES {s}.customers,
    store_id integer NOT NULL REFERENCES {s}.stores, status {s}.order_status NOT NULL,
    channel text NOT NULL, placed_at timestamptz NOT NULL, payment_method text NOT NULL);
CREATE TABLE {s}.order_lines (
    order_id integer NOT NULL REFERENCES {s}.orders, line_no integer NOT NULL,
    product_id integer NOT NULL REFERENCES {s}.products, quantity integer NOT NULL,
    line_amount numeric(12, 2) NOT NULL, PRIMARY KEY (order_id, line_no));
CREATE TABLE {s}.returns (
    return_id integer PRIMARY KEY, order_id integer NOT NULL REFERENCES {s}.orders,
    reason text NOT NULL, refunded numeric(12, 2) NOT NULL, returned_on date NOT NULL);
CREATE VIEW {s}.open_stores AS SELECT store_id, store_name, region_code FROM {s}.stores WHERE is_open;
"""


def add_reader(cur: psycopg.Cursor, schema: str, name: str, password: str) -> None:
    """Make `name` an account that can log in and read every table and view of `schema`, and nothing more.

    Run again, it keeps the account and sets its password: the schema it reads was dropped and made again,
    and its rights with it.
    """
    role = sql.Identifier(name)
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
    made = cur.fetchone() is not None
    cur.execute(
        sql.SQL("{} ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}").format(
            sql.SQL("ALTER" if made else "CREATE"), role, sql.Literal(password)
        )
    )
    s = sql.Identifier(schema)
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(s, role))
    cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(s, role))


def seed(conn: psycopg.Connection, schema: str, orders: int, reader: str = "", reader_password: str = "") -> dict:
    """Drop and make `schema` again, fill it, and add the reader if one is named. Returns the rows written."""
    s = sql.Identifier(schema)
    with conn.cursor() as cur:
        cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {s} CASCADE; CREATE SCHEMA {s};").format(s=s))
        cur.execute(sql.SQL(DDL).format(s=s))

        def insert(table: str, rows: list[tuple]) -> None:
            marks = sql.SQL(", ").join(sql.Placeholder() * len(rows[0]))
            cur.executemany(sql.SQL("INSERT INTO {}.{} VALUES ({})").format(s, sql.Identifier(table), marks), rows)

        rows = generate(orders)
        for table in TABLES:
            if table == "products":
                rows[table] = [(*row[:-1], Jsonb(row[-1])) for row in rows[table]]
            insert(table, rows[table])
        if reader:
            add_reader(cur, schema, reader, reader_password)
        conn.commit()
        cur.execute(sql.SQL("ANALYZE"))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--database", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--schema", default="public")
    parser.add_argument("--orders", type=int, default=20000)
    parser.add_argument("--reader", default="", help="also make an account that may only read the schema")
    args = parser.parse_args()
    reader_password = os.environ.get("GTF_READER_PASSWORD", "")
    if args.reader and not reader_password:
        parser.error("--reader needs the account's password in GTF_READER_PASSWORD")

    with psycopg.connect(
        host=args.host,
        port=args.port,
        dbname=args.database,
        user=args.user,
        password=os.environ.get("GTF_DB_PASSWORD"),
    ) as conn:
        rows = seed(conn, args.schema, args.orders, args.reader, reader_password)
    print(
        f"Seeded schema {args.schema!r}: "
        + ", ".join(f"{len(rows[t]):,} {t}" for t in ("orders", "order_lines", "returns"))
        + "."
    )


if __name__ == "__main__":
    main()
