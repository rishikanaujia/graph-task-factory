"""Fill a PostgreSQL schema with a made-up retail database, for trying the engine on a second database type.

Unlike the development MySQL database, this one declares its keys, uses
PostgreSQL's own types (an enum, booleans, numerics, timestamps with a zone,
JSON) and has a view. Everything in it is generated here from a fixed seed, so
two runs give the same database and nothing in it is anybody's data.

This is the only tool in the repository that writes to a database, and it is
not part of the engine: it connects with the driver directly, as an account
that may create tables, and drops and recreates the schema it is given.

    GTF_DB_PASSWORD="$(docker exec gtf-postgres printenv POSTGRES_PASSWORD)" \\
        uv run python dev_tools/seed_postgres.py --host 127.0.0.1 --port 5433 --database shop --user postgres
"""

from __future__ import annotations

import argparse
import os
import random
from datetime import date, datetime, timedelta, timezone

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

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

REGIONS = [
    ("NE", "North East", "United Kingdom"), ("NW", "North West", "United Kingdom"), ("LDN", "London", "United Kingdom"),
    ("SC", "Scotland", "United Kingdom"), ("WA", "Wales", "United Kingdom"), ("DUB", "Dublin", "Ireland"),
    ("CRK", "Cork", "Ireland"), ("IDF", "Île-de-France", "France"),
]  # fmt: skip
CATEGORIES = [
    ("Running Shoes", "Footwear"), ("Walking Boots", "Footwear"), ("Sandals", "Footwear"), ("Rain Jackets", "Clothing"),
    ("Base Layers", "Clothing"), ("Fleeces", "Clothing"), ("Tents", "Camping"), ("Sleeping Bags", "Camping"),
    ("Stoves", "Camping"), ("Day Packs", "Bags"), ("Travel Bags", "Bags"), ("Head Torches", "Accessories"),
    ("Water Bottles", "Accessories"), ("Maps & Guides", "Accessories"),
]  # fmt: skip
ADJECTIVES = ["Alpine", "Coastal", "Summit", "Trail", "Ridge", "Harbour", "Moorland", "Glen", "Fell", "Tarn"]
SEGMENTS = ["Consumer", "Club Member", "Trade", "Education"]
TIERS = ["Bronze", "Silver", "Gold", None]
CHANNELS = ["In Store", "Web", "Mobile App", "Phone"]
PAYMENTS = ["Card", "Cash", "Gift Card", "Account"]
STATUSES = ["delivered"] * 6 + ["shipped", "placed", "returned", "cancelled"]
REASONS = ["Wrong size", "Faulty", "Changed mind", "Arrived late", "Not as described"]
FORMATS = ["High Street", "Retail Park", "Outlet"]
FIRST = ["Ada", "Ben", "Cara", "Dev", "Elin", "Finn", "Gwen", "Hari", "Isla", "Jon", "Kit", "Lena", "Milo", "Nia"]
LAST = ["Archer", "Bell", "Cole", "Drake", "Ellis", "Frost", "Grant", "Hale", "Ives", "Joyce", "Kerr", "Lowe"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--database", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--schema", default="public")
    parser.add_argument("--orders", type=int, default=20000)
    args = parser.parse_args()
    rng = random.Random(11)  # noqa: S311 - made-up data, not a secret
    s = sql.Identifier(args.schema)
    start = date(2024, 1, 1)

    with (
        psycopg.connect(
            host=args.host,
            port=args.port,
            dbname=args.database,
            user=args.user,
            password=os.environ.get("GTF_DB_PASSWORD"),
        ) as conn,
        conn.cursor() as cur,
    ):
        cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {s} CASCADE; CREATE SCHEMA {s};").format(s=s))
        cur.execute(sql.SQL(DDL).format(s=s))

        def insert(table: str, rows: list[tuple]) -> None:
            marks = sql.SQL(", ").join(sql.Placeholder() * len(rows[0]))
            cur.executemany(sql.SQL("INSERT INTO {}.{} VALUES ({})").format(s, sql.Identifier(table), marks), rows)

        insert("regions", REGIONS)
        stores = [
            (i, f"{rng.choice(ADJECTIVES)} Outdoors {REGIONS[i % 8][1]} {i}", REGIONS[i % 8][0], FORMATS[i % 3],
             start - timedelta(days=rng.randrange(200, 4000)), i % 9 != 0)
            for i in range(1, 41)
        ]  # fmt: skip
        insert("stores", stores)
        insert("categories", [(i, name, dept) for i, (name, dept) in enumerate(CATEGORIES, 1)])
        countries = ["United Kingdom", "Ireland", "France", "Germany", "Portugal", "Vietnam"]
        insert("suppliers", [(i, f"{LAST[i % 12]} & {LAST[(i * 5) % 12]} Supply {i}", countries[i % 6], "ABC"[i % 3])
                             for i in range(1, 31)])  # fmt: skip
        products = [
            (i, f"{rng.choice(ADJECTIVES)} {CATEGORIES[i % 14][0][:-1]} {i}", i % 14 + 1, rng.randrange(1, 31),
             round(rng.uniform(4, 320), 2), i % 17 == 0,
             Jsonb({"colour": rng.choice(["red", "blue", "green", "black"]), "weight_g": rng.randrange(80, 3000)}))
            for i in range(1, 401)
        ]  # fmt: skip
        insert("products", products)
        customers = [
            (i, f"{rng.choice(FIRST)} {rng.choice(LAST)}", f"customer{i}@example.com", SEGMENTS[min(rng.randrange(7), 3)],
             rng.choice(REGIONS)[0], start - timedelta(days=rng.randrange(0, 2500)), rng.choice(TIERS))
            for i in range(1, 3001)
        ]  # fmt: skip
        insert("customers", customers)
        orders, lines, returns = [], [], []
        for i in range(1, args.orders + 1):
            status = rng.choice(STATUSES)
            placed = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=rng.randrange(0, 60 * 24 * 700))  # noqa: UP017
            orders.append((i, rng.randrange(1, 3001), rng.randrange(1, 41), status, rng.choice(CHANNELS), placed,
                           rng.choice(PAYMENTS)))  # fmt: skip
            total = 0.0
            for line in range(1, rng.randrange(1, 5) + 1):
                product = rng.choice(products)
                quantity = rng.randrange(1, 4)
                amount = round(float(product[4]) * quantity, 2)
                total += amount
                lines.append((i, line, product[0], quantity, amount))
            if status == "returned":
                returns.append((len(returns) + 1, i, rng.choice(REASONS), round(total, 2),
                                placed.date() + timedelta(days=rng.randrange(1, 30))))  # fmt: skip
        insert("orders", orders)
        insert("order_lines", lines)
        insert("returns", returns)
        conn.commit()
        cur.execute(sql.SQL("ANALYZE"))
    print(f"Seeded schema {args.schema!r}: {len(orders):,} orders, {len(lines):,} lines, {len(returns):,} returns.")


if __name__ == "__main__":
    main()
