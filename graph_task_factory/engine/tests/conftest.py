"""Fixtures shared by the engine's tests. None needs a model, a network or a server."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import build_graph
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType

SHOP_SQL = """
CREATE TABLE regions (
    region_cd TEXT PRIMARY KEY,
    region_name VARCHAR(40) NOT NULL
);
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    customer_name VARCHAR(80) NOT NULL,
    segment CHAR(3),
    region_cd TEXT REFERENCES regions(region_cd),
    signup_date DATE,
    is_active BOOLEAN,
    lifetime_value DECIMAL(12, 2)
);
CREATE TABLE orders (
    order_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    customer_id INTEGER,
    placed_at TIMESTAMP,
    amount REAL,
    receipt BLOB,
    payload JSON,
    PRIMARY KEY (order_id, line_no),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);
CREATE VIEW active_customers AS SELECT customer_id, customer_name FROM customers WHERE is_active = 1;
INSERT INTO regions VALUES ('W', 'West'), ('E', 'East');
INSERT INTO customers VALUES
    (1, 'Acme', 'ENT', 'W', '2024-01-05', 1, 1200.50),
    (2, 'Birch', 'SMB', 'E', '2024-02-11', 0, 90.00),
    (3, 'Cedar', 'SMB', 'W', '2024-03-20', 1, 310.25);
INSERT INTO orders VALUES
    (10, 1, 1, '2024-04-01 10:00:00', 100.0, NULL, NULL),
    (10, 2, 1, '2024-04-01 10:00:00', 50.0, NULL, NULL),
    (11, 1, 3, '2024-04-02 09:30:00', 75.5, NULL, NULL);
"""


@pytest.fixture
def shop_path(tmp_path: Path) -> Path:
    """A small SQLite database: three tables with keys, and a view."""
    path = tmp_path / "shop.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(SHOP_SQL)
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def shop_settings(shop_path: Path) -> ConnectionSettings:
    return ConnectionSettings(type=DatabaseType.SQLITE, database=str(shop_path))


def _people_rows() -> list[tuple]:
    """120 people whose columns each show one thing a build has to recognise."""
    segments = ["ENT", "SMB", "MID", "GOV"]
    regions = ["West", "East", "North", "South", "WEST"]  # the same region stored two ways
    rows = []
    for i in range(120):
        rows.append(
            (
                i + 1,  # person_id: a whole-number key
                f"P-{i:05d}",  # badge_code: unique codes as text
                f"Person Number {i}",  # full_name: many distinct short values
                segments[i % 4],  # segment: a category
                regions[i % 5],  # region: a category with two spellings of one value
                f"person{i}@example.com",  # email: personal data by its name
                f"+1 617-555-{1000 + i}",  # contact: personal data by its values only
                f"{(i % 28) + 1:02d}-MAR-24",  # joined: dates written as text
                str(2000 + i % 12),  # cohort: numbers written as text
                ("note " * 40) + str(i),  # notes: free text
                None,  # unused: no value in any row
                float(i) * 1.5,  # score: a measure
            )
        )
    return rows


PEOPLE_SQL = """
CREATE TABLE people (
    person_id INTEGER PRIMARY KEY,
    badge_code TEXT,
    full_name TEXT,
    segment TEXT,
    region TEXT,
    email TEXT,
    contact TEXT,
    joined TEXT,
    cohort TEXT,
    notes TEXT,
    unused TEXT,
    score REAL,
    photo BLOB
);
CREATE TABLE teams (team_cd TEXT PRIMARY KEY, team_name TEXT, region TEXT);
INSERT INTO teams VALUES ('A', 'Alpha', 'West'), ('B', 'Beta', 'East'), ('C', 'Gamma', 'West');
CREATE VIEW western AS SELECT full_name, region FROM people WHERE region IN ('West', 'WEST');
"""


@pytest.fixture
def people_path(tmp_path: Path) -> Path:
    """A database whose columns cover every role, both ways of marking personal data, and a view."""
    path = tmp_path / "people.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(PEOPLE_SQL)
    conn.executemany("INSERT INTO people VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL)", _people_rows())
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def people_settings(people_path: Path) -> ConnectionSettings:
    return ConnectionSettings(type=DatabaseType.SQLITE, database=str(people_path))


SCHOOL_SQL = """
CREATE TABLE departments (dept_code TEXT, dept_name TEXT, is_active TEXT);
CREATE TABLE courses (course_no TEXT, dept_code TEXT, title TEXT, is_active TEXT);
CREATE TABLE offerings (offering_ref TEXT, course_no TEXT, offer_dept TEXT, term TEXT);
CREATE TABLE teams (id INTEGER, name TEXT);
CREATE TABLE members (member_ref TEXT, team_id INTEGER, full_name TEXT);
CREATE TABLE alumni (alum_ref TEXT, full_name TEXT);
CREATE TABLE parent (pid INTEGER PRIMARY KEY, label TEXT);
CREATE TABLE child (cid INTEGER, pid INTEGER REFERENCES parent(pid));
INSERT INTO parent VALUES (1, 'one'), (2, 'two');
INSERT INTO child VALUES (10, 1), (11, 1), (12, 2);
"""


@pytest.fixture
def school_path(tmp_path: Path) -> Path:
    """A database with no keys declared except one, shaped to show each kind of join evidence.

    - courses.dept_code -> departments.dept_code: same name, many to one, every value present.
    - departments.is_active and courses.is_active: same name, two Y/N flags that mean nothing together.
    - offerings.course_no -> courses.course_no: same name, many to one.
    - offerings.offer_dept -> departments.dept_code: different names, found by values alone.
    - members.team_id -> teams.id: named for the other table's key.
    - members.full_name and alumni.full_name: same name, almost no values in common.
    - child.pid -> parent.pid: declared by the database, so not inferred again.
    """
    path = tmp_path / "school.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(SCHOOL_SQL)
    # Codes without digits, so the build sees them as categories and indexes them.
    codes = ["MATH", "PHYS", "CHEM", "BIOL", "HIST", "MUSI", "ECON", "ARCH", "CIVL", "MECH", "ELEC", "NUCL"]
    depts = [(codes[i], f"Department {i}", "Y" if i % 2 else "N") for i in range(12)]
    courses = [(f"C{i:03d}", codes[i % 12], f"Course title {i}", "Y" if i % 3 else "N") for i in range(60)]
    offerings = [(f"O{i:04d}", f"C{i % 60:03d}", codes[i % 8], f"T{i % 4}") for i in range(200)]
    teams = [(i, f"Team {i}") for i in range(1, 9)]
    members = [(f"M{i:03d}", i % 8 + 1, f"Member Person {i}") for i in range(40)]
    alumni = [(f"A{i:03d}", f"Member Person {i}" if i < 2 else f"Alumni Person {i}") for i in range(40)]
    conn.executemany("INSERT INTO departments VALUES (?,?,?)", depts)
    conn.executemany("INSERT INTO courses VALUES (?,?,?,?)", courses)
    conn.executemany("INSERT INTO offerings VALUES (?,?,?,?)", offerings)
    conn.executemany("INSERT INTO teams VALUES (?,?)", teams)
    conn.executemany("INSERT INTO members VALUES (?,?,?)", members)
    conn.executemany("INSERT INTO alumni VALUES (?,?)", alumni)
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def school_settings(school_path: Path) -> ConnectionSettings:
    return ConnectionSettings(type=DatabaseType.SQLITE, database=str(school_path))


SALES_SQL = """
CREATE TABLE regions (region_cd TEXT, region_name TEXT);
CREATE TABLE customers (customer_ref TEXT, customer_name TEXT, segment TEXT, region_cd TEXT, email TEXT);
CREATE TABLE orders (
    order_ref TEXT, customer_ref TEXT, status TEXT, channel TEXT, amount REAL, priority_code INTEGER
);
CREATE TABLE lonely (thing TEXT, kind TEXT);
"""


@pytest.fixture
def sales_paths(tmp_path: Path) -> tuple[Path, Path]:
    """A database of three joined tables and one that joins nothing, and its graph store.

    Returns (database file, graph store).

    orders -> customers -> regions, each many to one, none declared. `email`
    is personal data. `amount` is a measure; `priority_code` is a number that
    labels and does not measure.
    """
    db = tmp_path / "sales.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SALES_SQL)
    regions = [
        ("NO", "North"),
        ("SO", "South"),
        ("EA", "East"),
        ("WE", "West"),
        ("CE", "Central"),
        ("IS", "Islands"),
    ]
    conn.executemany("INSERT INTO regions VALUES (?,?)", regions)
    segments = ["ENT", "SMB", "GOV"]
    conn.executemany(
        "INSERT INTO customers VALUES (?,?,?,?,?)",
        [
            (f"C{i:03d}", f"Customer Name {i}", segments[i % 3], regions[i % 6][0], f"c{i}@example.com")
            for i in range(60)
        ],
    )
    statuses, channels = ["DELIVERED", "CANCELLED", "OPEN"], ["Web", "Phone", "Store", "Partner"]
    conn.executemany(
        "INSERT INTO orders VALUES (?,?,?,?,?,?)",
        [(f"O{i:04d}", f"C{i % 60:03d}", statuses[i % 3], channels[i % 4], 10.0 + i % 50, i % 3) for i in range(600)],
    )
    conn.executemany("INSERT INTO lonely VALUES (?,?)", [(f"Thing {i}", "A" if i % 2 else "B") for i in range(30)])
    conn.commit()
    conn.close()
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector:
        build_graph(connector, tmp_path / "g", "sales")
    return db, tmp_path / "g"
