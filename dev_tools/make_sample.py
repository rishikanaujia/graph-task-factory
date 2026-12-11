"""Write the sample database shipped in `examples/`: the made-up Shop data as one SQLite file.

The sample is for trying Graph Task Factory with nothing to install but the
project: no database server, no container. It holds the same made-up shop as
the PostgreSQL development database (`shop_data.py`), with its keys declared,
fewer orders so that the file stays small, and the view of open stores.

It writes a new file and nothing else; it refuses to replace one that exists.

    uv run python dev_tools/make_sample.py examples/shop.sqlite
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from shop_data import TABLES, generate

# A guess at a size that keeps the file near 2 MB while leaving every table with
# enough rows for joins and groups to mean something.
SAMPLE_ORDERS = 6000

DDL = """
CREATE TABLE regions (region_code TEXT PRIMARY KEY, region_name TEXT NOT NULL, country TEXT NOT NULL);
CREATE TABLE stores (
    store_id INTEGER PRIMARY KEY, store_name TEXT NOT NULL, region_code TEXT NOT NULL REFERENCES regions (region_code),
    format TEXT NOT NULL, opened_on TEXT NOT NULL, is_open INTEGER NOT NULL);
CREATE TABLE categories (category_id INTEGER PRIMARY KEY, category_name TEXT NOT NULL, department TEXT NOT NULL);
CREATE TABLE suppliers (
    supplier_id INTEGER PRIMARY KEY, supplier_name TEXT NOT NULL, country TEXT NOT NULL, tier TEXT NOT NULL);
CREATE TABLE products (
    product_id INTEGER PRIMARY KEY, product_name TEXT NOT NULL, category_id INTEGER NOT NULL REFERENCES categories (category_id),
    supplier_id INTEGER NOT NULL REFERENCES suppliers (supplier_id), unit_price REAL NOT NULL,
    is_discontinued INTEGER NOT NULL, attributes TEXT);
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, email TEXT NOT NULL, segment TEXT NOT NULL,
    region_code TEXT NOT NULL REFERENCES regions (region_code), joined_on TEXT NOT NULL, loyalty_tier TEXT);
CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers (customer_id),
    store_id INTEGER NOT NULL REFERENCES stores (store_id), status TEXT NOT NULL,
    channel TEXT NOT NULL, placed_at TEXT NOT NULL, payment_method TEXT NOT NULL);
CREATE TABLE order_lines (
    order_id INTEGER NOT NULL REFERENCES orders (order_id), line_no INTEGER NOT NULL,
    product_id INTEGER NOT NULL REFERENCES products (product_id), quantity INTEGER NOT NULL,
    line_amount REAL NOT NULL, PRIMARY KEY (order_id, line_no));
CREATE TABLE returns (
    return_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders (order_id),
    reason TEXT NOT NULL, refunded REAL NOT NULL, returned_on TEXT NOT NULL);
CREATE VIEW open_stores AS SELECT store_id, store_name, region_code FROM stores WHERE is_open = 1;
"""


def _value(value: object) -> object:
    """A value as SQLite stores it: JSON as text, dates and times as ISO text, booleans as 0 or 1."""
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    if isinstance(value, bool):
        return int(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()  # type: ignore[union-attr]
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", type=Path, help="the SQLite file to write; it must not exist")
    parser.add_argument("--orders", type=int, default=SAMPLE_ORDERS)
    args = parser.parse_args()
    if args.path.exists():
        raise SystemExit(f"{args.path} exists; remove it first to write it again")
    rows = generate(args.orders)
    with sqlite3.connect(args.path) as conn:
        conn.executescript(DDL)
        for table in TABLES:
            marks = ", ".join("?" * len(rows[table][0]))
            conn.executemany(f"INSERT INTO {table} VALUES ({marks})", [tuple(map(_value, r)) for r in rows[table]])  # noqa: S608 - table names are this file's own
        conn.execute("ANALYZE")
    conn.close()
    print(
        f"Wrote {args.path}: " + ", ".join(f"{len(rows[t]):,} {t}" for t in ("orders", "order_lines", "returns")) + "."
    )


if __name__ == "__main__":
    main()
