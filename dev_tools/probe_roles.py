"""Measure which agent roles a model can do, judged by running what it writes.

Each role is given five requests shaped like its real work, on a small database
made here. Nothing is judged by opinion:

- every answer must fit its schema;
- an author's and a solver's SQL is run; the solver's result is compared with a
  reference result, the author's must return rows and its question must use no
  column identifier (a name with an underscore, which no person would say).

The models used are the ones the environment names for each role (`.env` in the
current folder is loaded), so the same tool measures the local model and a
gateway model. Not part of the engine or its tests; the real prompts arrive
with the slices that build each agent.

    DEFAULT_PROVIDER=ollama uv run python dev_tools/probe_roles.py
"""

from __future__ import annotations

import os
import re
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict

from graph_task_factory.engine.config import ModelSettings
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm.base import Role
from graph_task_factory.engine.llm.roles import client_for

SCHEMA_SQL = """
CREATE TABLE regions (region_cd TEXT PRIMARY KEY, region_name TEXT);
CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, customer_name TEXT, segment TEXT, region_cd TEXT);
CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER, status TEXT, quarter_cd TEXT, amount REAL);
"""
SCHEMA_TEXT = """Tables (SQLite):
- regions(region_cd, region_name): 4 rows. region_name values: 'West', 'East', 'North', 'South'
- customers(customer_id, customer_name, segment, region_cd): 40 rows. segment values: 'ENT', 'SMB', 'GOV'
  ('ENT' means enterprise, 'SMB' small business, 'GOV' government)
- orders(order_id, customer_id, status, quarter_cd, amount): 400 rows.
  status values: 'DELIVERED', 'CANCELLED', 'OPEN'. quarter_cd values: '2026Q1', '2026Q2', '2026Q3', '2026Q4'
Joins: customers.region_cd = regions.region_cd; orders.customer_id = customers.customer_id"""
# Identifiers no person would say. Table names here are ordinary words
# ("customers", "orders") and are fine in a question; these are not.
NAMES = ("region_cd", "region_name", "customer_id", "customer_name", "quarter_cd", "order_id")


def make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA_SQL)
    regions = [("W", "West"), ("E", "East"), ("N", "North"), ("S", "South")]
    conn.executemany("INSERT INTO regions VALUES (?,?)", regions)
    segments = ["ENT", "SMB", "GOV"]
    conn.executemany(
        "INSERT INTO customers VALUES (?,?,?,?)",
        [(i, f"Customer {i}", segments[i % 3], regions[i % 4][0]) for i in range(1, 41)],
    )
    statuses = ["DELIVERED", "DELIVERED", "CANCELLED", "OPEN"]
    conn.executemany(
        "INSERT INTO orders VALUES (?,?,?,?,?)",
        [(i, i % 40 + 1, statuses[i % 4], f"2026Q{i % 4 + 1}", float(10 + i % 37)) for i in range(1, 401)],
    )
    conn.commit()
    conn.close()


def run(path: Path, sql: str) -> list[tuple] | str:
    """The rows a query returns, or the error as text. Read-only, one statement."""
    if not re.match(r"^\s*(select|with)\b", sql, re.I) or ";" in sql.strip().rstrip(";"):
        return "not a single SELECT"
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            return conn.execute(sql.strip().rstrip(";")).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        return f"{type(e).__name__}: {e}"


def same(a: list[tuple], b: list[tuple]) -> bool:
    """Equal as sets of rows, numbers to two decimals. Row order and column names do not count."""

    def norm(rows: list[tuple]) -> list[tuple]:
        return sorted(tuple(round(v, 2) if isinstance(v, float) else v for v in r) for r in rows)

    try:
        return norm(a) == norm(b)
    except TypeError:
        return False


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Intent(_Model):
    title: str
    intent: str
    would_anyone_ask: bool


class Task(_Model):
    question: str
    sql: str


class Query(_Model):
    sql: str


class Description(_Model):
    description: str


# (question, reference SQL) pairs the solver is measured on.
SOLVER_CASES = [
    (
        "How many customers are in the enterprise segment?",
        "SELECT COUNT(*) FROM customers WHERE segment = 'ENT'",
    ),
    (
        "What is the total amount of delivered orders in the second quarter of 2026?",
        "SELECT SUM(amount) FROM orders WHERE status = 'DELIVERED' AND quarter_cd = '2026Q2'",
    ),
    (
        "For each region name, how many customers are there?",
        "SELECT r.region_name, COUNT(*) FROM customers c JOIN regions r ON r.region_cd = c.region_cd "
        "GROUP BY r.region_name",
    ),
    (
        "What is the total amount of delivered orders for each region name, for government customers only?",
        "SELECT r.region_name, SUM(o.amount) FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
        "JOIN regions r ON r.region_cd = c.region_cd WHERE o.status = 'DELIVERED' AND c.segment = 'GOV' "
        "GROUP BY r.region_name",
    ),
    (
        "Which three customers have the highest total amount of delivered orders? Give each customer's name and total.",
        "SELECT c.customer_name, SUM(o.amount) AS t FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
        "WHERE o.status = 'DELIVERED' GROUP BY c.customer_name ORDER BY t DESC, c.customer_name LIMIT 3",
    ),
]
OUTLINES = [
    "Tables: customers. Filter: customers.segment = 'ENT'. Return: a count of rows. Shape: filter.",
    "Tables: orders. Filters: orders.status = 'DELIVERED', orders.quarter_cd = '2026Q2'. "
    "Return: sum of orders.amount. Shape: aggregate.",
    "Tables: customers joined to regions on region_cd. "
    "Return: count of customers per regions.region_name. Shape: aggregate.",
    "Tables: orders joined to customers on customer_id, customers joined to regions on region_cd. "
    "Filters: orders.status = 'DELIVERED', customers.segment = 'GOV'. "
    "Return: sum of orders.amount per regions.region_name. Shape: aggregate.",
    "Tables: orders joined to customers on customer_id. Filter: orders.status = 'CANCELLED'. "
    "Return: the three customers.customer_name with the most cancelled orders. Shape: ranking.",
]


def probe(role: Role, client, db: Path) -> dict:  # noqa: ANN001
    fits = ran = good = 0
    ways: dict[str, int] = {}
    seconds, notes = [], []
    for i in range(5):
        started = time.monotonic()
        try:
            if role is Role.DESIGNER:
                answer = client.generate(
                    system="You turn the outline of a database query into what a person would want to know. "
                    "Write the intent in plain words. Never name a table or a column.",
                    prompt=f"{SCHEMA_TEXT}\n\nOutline: {OUTLINES[i]}",
                    schema=Intent,
                )
                ok = not any(n in answer.intent.lower() for n in NAMES)
                ran += 1
                good += ok
                if not ok:
                    notes.append(f"case {i + 1}: intent uses a column identifier")
            elif role is Role.AUTHOR:
                answer = client.generate(
                    system="You write one question in plain words and one SQLite SELECT that answers it exactly. "
                    "The question must not name any table or column. Filter with stored values exactly as listed.",
                    prompt=f"{SCHEMA_TEXT}\n\nWrite the task for this outline: {OUTLINES[i]}",
                    schema=Task,
                )
                rows = run(db, answer.sql)
                if isinstance(rows, str):
                    notes.append(f"case {i + 1}: SQL failed: {rows[:80]}")
                else:
                    ran += 1
                    leaked = [n for n in NAMES if n in answer.question.lower()]
                    if rows and not leaked:
                        good += 1
                    else:
                        notes.append(f"case {i + 1}: " + ("no rows" if not rows else f"question names {leaked[0]}"))
            elif role is Role.SOLVER:
                question, reference = SOLVER_CASES[i]
                answer = client.generate(
                    system="You write one SQLite SELECT that answers the question exactly. "
                    "Use only the tables and columns listed, and stored values exactly as listed.",
                    prompt=f"{SCHEMA_TEXT}\n\nQuestion: {question}",
                    schema=Query,
                )
                rows = run(db, answer.sql)
                if isinstance(rows, str):
                    notes.append(f"case {i + 1}: SQL failed: {rows[:80]}")
                else:
                    ran += 1
                    if same(rows, run(db, reference)):  # type: ignore[arg-type]
                        good += 1
                    else:
                        notes.append(f"case {i + 1}: result differs from the reference")
            else:
                answer = client.generate(
                    system="You say in one or two plain sentences what a SQL query returns.",
                    prompt=f"{SCHEMA_TEXT}\n\nQuery: {SOLVER_CASES[i][1]}",
                    schema=Description,
                )
                ran += 1
                good += bool(answer.description.strip())
            fits += 1
            ways[client.last_way] = ways.get(client.last_way, 0) + 1
        except LLMError as e:
            notes.append(f"case {i + 1}: {str(e)[:110]}")
        seconds.append(time.monotonic() - started)
    return {
        "role": role.value,
        "model": f"{client.provider}/{client.model}",
        "fits": fits,
        "ran": ran,
        "good": good,
        "ways": ways,
        "median_seconds": round(statistics.median(seconds), 1),
        "max_seconds": round(max(seconds), 1),
        "notes": notes,
    }


def main() -> None:
    load_dotenv(Path.cwd() / ".env", override=False)
    settings = ModelSettings.from_env(os.environ)
    wanted = [Role(r) for r in sys.argv[1:]] or list(Role)
    what = {
        Role.DESIGNER: "intent uses no column identifier",
        Role.AUTHOR: "SQL returns rows and the question uses no column identifier",
        Role.SOLVER: "result equals the reference result",
        Role.DESCRIBER: "a description was given",
    }
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "probe.sqlite"
        make_db(db)
        for role in wanted:
            try:
                client = client_for(settings.for_role(role), settings)
            except LLMError as e:
                print(f"{role.value}: cannot be configured: {e}")
                continue
            r = probe(role, client, db)
            print(
                f"{r['role']:<9} {r['model']:<28} fit the schema {r['fits']}/5 ({r['ways']}); "
                f"{what[role]}: {r['good']}/5; median {r['median_seconds']} s, longest {r['max_seconds']} s"
            )
            for note in r["notes"]:
                print(f"            {note}")


if __name__ == "__main__":
    main()
