"""What a task's SQL may be, tried with statements built to get past the rules (docs/SECURITY_REVIEW.md).

Every statement here was found, by the security review, to pass the checks while reading what it may not or
doing more than read. Each is refused now, before anything is sent to a database; and ordinary queries pass.
"""

# Each statement is kept on one line, as it was tried.
# ruff: noqa: E501

from __future__ import annotations

import pytest

from graph_task_factory.engine import sql
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import SqlError
from graph_task_factory.engine.models import DatabaseType as D
from graph_task_factory.engine.solvers.run import Readable, run_written

TABLES = {"orders": {"id", "customer_id", "total", "code"}, "customers": {"id", "name", "email", "ssn"}}
OFF_LIMITS = {("customers", "email"), ("customers", "ssn")}


def verdict(kind: D, text: str) -> str:
    """How the static rules read a statement: "ok", or the first reason it is refused."""
    try:
        tree = sql.parse(text, kind)
    except SqlError as e:
        return f"unreadable: {e}"
    refused = sql.not_read_only(tree)
    if refused:
        return f"not a read: {refused}"
    beyond = sql.beyond_the_scope(tree, TABLES, OFF_LIMITS)
    return f"beyond: {beyond.says()}" if beyond else "ok"


@pytest.mark.parametrize(
    ("kind", "text", "said"),
    [
        (D.POSTGRESQL, "SELECT query_to_xml('SELECT * FROM customers', true, false, '')", "calls query_to_xml"),
        (D.POSTGRESQL, "SELECT table_to_xml('customers', true, false, '')", "calls table_to_xml"),
        (D.POSTGRESQL, "SELECT pg_read_file('/etc/passwd')", "calls pg_read_file"),
        (D.POSTGRESQL, "SELECT lo_import('/etc/passwd')", "calls lo_import"),
        (D.POSTGRESQL, "SELECT dblink_exec('dbname=x', 'DROP TABLE orders')", "calls dblink_exec"),
        (D.POSTGRESQL, "SELECT pg_sleep(1000)", "calls pg_sleep"),
        (D.POSTGRESQL, "SELECT pg_terminate_backend(1)", "calls pg_terminate_backend"),
        (D.POSTGRESQL, "SELECT pg_advisory_lock(1)", "calls pg_advisory_lock"),
        (D.POSTGRESQL, "SELECT set_config('statement_timeout', '0', false)", "calls set_config"),
        (D.POSTGRESQL, "SELECT nextval('orders_id_seq')", "calls nextval"),
        (D.POSTGRESQL, "SELECT * FROM LATERAL pg_ls_dir('/') t", "calls pg_ls_dir"),
        (
            D.POSTGRESQL,
            "SELECT a_function_of_the_customers_own(id) FROM orders",
            "calls a_function_of_the_customers_own",
        ),
        (D.POSTGRESQL, "SELECT generate_series(1, 100000000000)", "of the server or the account"),
        (D.POSTGRESQL, "SELECT current_user", "of the server or the account"),
        (D.POSTGRESQL, "SELECT version()", "of the server or the account"),
        (D.MYSQL, "SELECT LOAD_FILE('/etc/passwd')", "calls load_file"),
        (D.MYSQL, "SELECT SLEEP(100)", "calls sleep"),
        (D.MYSQL, "SELECT BENCHMARK(1000000000, MD5('x'))", "calls benchmark"),
        (D.MYSQL, "SELECT GET_LOCK('a', 100)", "calls get_lock"),
        (D.MYSQL, "SELECT RELEASE_ALL_LOCKS()", "calls release_all_locks"),
        (D.MYSQL, "SELECT mysql.myfunc(1)", "by a qualified name"),
        (D.MYSQL, "SELECT @@global.secure_file_priv, @@datadir", "variable of the session or the server"),
        (D.MYSQL, "SELECT @leftover", "variable of the session or the server"),
        (D.SQLITE, "SELECT load_extension('/tmp/x.so')", "calls load_extension"),
        (D.SQLITE, "SELECT writefile('/tmp/x', 'y')", "calls writefile"),
        (D.SQLITE, "SELECT readfile('/etc/passwd')", "calls readfile"),
    ],
)
def test_a_tasks_sql_calls_only_the_functions_it_may(kind: D, text: str, said: str) -> None:
    """A function can run SQL given as text, read a file, sleep, hold a lock, end a session or reach another
    server. Each of these is refused as not a read, naming the function; so is one the parser has never heard
    of, a customer's own among them."""
    found = verdict(kind, text)
    assert found.startswith("not a read: ") and said in found


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        (D.MYSQL, "SELECT id FROM orders /*! UNION SELECT authentication_string FROM mysql.user */"),
        (D.MYSQL, "SELECT id FROM orders /*!50000 UNION SELECT ssn FROM customers */"),
        (D.MYSQL, "SELECT id /*! INTO OUTFILE '/tmp/x' */ FROM orders"),
        (D.MYSQL, "SELECT id FROM orders /*! FOR UPDATE */"),
        (D.MYSQL, "SELECT /*+ MAX_EXECUTION_TIME(4294967295) */ id FROM orders"),
        (D.POSTGRESQL, "SELECT /*+ SeqScan(orders) */ id FROM orders"),
    ],
)
def test_a_comment_the_database_would_run_or_obey_is_refused(kind: D, text: str) -> None:
    """MySQL runs what is inside /*! */, and a hint in /*+ */ can lift the time limit. The parser reads both as
    comments, so what was checked would not be what ran."""
    assert verdict(kind, text).startswith("unreadable: The SQL holds /*! or /*+")


def test_an_ordinary_comment_is_still_allowed() -> None:
    """A note beside a query changes nothing the database does."""
    assert verdict(D.MYSQL, "SELECT id FROM orders -- the orders\n WHERE total > 5 /* big ones */") == "ok"


@pytest.mark.parametrize(
    ("kind", "text", "named"),
    [
        (
            D.SQLITE,
            "SELECT s.token, (WITH secrets AS (SELECT 1 AS a) SELECT a FROM secrets) AS one FROM secrets s",
            "secrets",
        ),
        (
            D.SQLITE,
            "SELECT name FROM sqlite_master WHERE 1 IN (WITH sqlite_master AS (SELECT 1 a) SELECT a FROM sqlite_master)",
            "sqlite_master",
        ),
        (
            D.POSTGRESQL,
            "WITH pg_shadow AS (SELECT 1 AS x) SELECT s.passwd FROM pg_catalog.pg_shadow s",
            "pg_catalog.pg_shadow",
        ),
        (D.MYSQL, "WITH user AS (SELECT 1 AS x) SELECT u.authentication_string FROM mysql.user u", "mysql.user"),
        (D.POSTGRESQL, "SELECT id FROM other.orders", "other.orders"),
        (D.POSTGRESQL, "SELECT id FROM otherdb.public.orders", "otherdb.public.orders"),
        (D.MYSQL, "SELECT id FROM `mysql`.`orders`", "mysql.orders"),
        (D.POSTGRESQL, "SELECT id FROM public.orders", "public.orders"),
    ],
)
def test_a_table_outside_the_scope_is_not_hidden_by_a_with_or_reached_by_a_schema(
    kind: D, text: str, named: str
) -> None:
    """A name a WITH gives holds only where that WITH can be seen; given in some corner of a statement, it made
    every table of that name look like no table. And a table named with a schema or a database is not one of
    the scope's, whatever its last name is."""
    assert verdict(kind, text) == f"beyond: The SQL reads tables that are not in the scope: {named}."


@pytest.mark.parametrize(
    "text",
    [
        "SELECT c.ssn FROM customers c WHERE 1 IN (WITH customers AS (SELECT 1 AS a) SELECT a FROM customers)",
        "WITH customers AS (SELECT * FROM customers) SELECT ssn FROM customers",
        "WITH a AS (SELECT 1 AS n), b AS (SELECT ssn FROM customers) SELECT * FROM b",
        "SELECT row_to_json(c) FROM customers c, (SELECT 1 AS z) d",
        "SELECT c FROM customers c, (SELECT 1 AS z) d",
        "SELECT c::text FROM customers c CROSS JOIN (SELECT 1 AS z) d",
        "SELECT to_jsonb(customers) FROM customers, (SELECT 1 AS z) d",
        "SELECT CASE WHEN c.ssn = o.code THEN 1 ELSE 0 END FROM customers c, orders o",
        "SELECT c.ssn = o.code FROM customers c JOIN orders o ON o.customer_id = c.id",
        "TABLE customers",
    ],
)
def test_a_column_that_is_off_limits_is_not_read_through_a_with_a_whole_row_or_a_comparison(text: str) -> None:
    """A WITH named after the table it reads; a table's own name used as a value, which is its whole row; an
    equality between two tables' columns in what is returned, which says something of the values."""
    found = verdict(D.POSTGRESQL, text)
    assert found.startswith("beyond: The SQL uses columns marked as personal data") and "customers.ssn" in found


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        (D.POSTGRESQL, "SELECT name, COUNT(*) FROM customers c JOIN orders o ON o.customer_id = c.id GROUP BY name"),
        (
            D.POSTGRESQL,
            "WITH big AS (SELECT customer_id, SUM(total) AS t FROM orders GROUP BY customer_id) SELECT c.name, big.t FROM big JOIN customers c ON c.id = big.customer_id",
        ),
        (D.POSTGRESQL, "WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n WHERE i < 3) SELECT i FROM n"),
        (
            D.POSTGRESQL,
            "SELECT LOWER(name), ROUND(AVG(total), 2), DATE_TRUNC('month', NOW()), AGE(NOW()) FROM customers c JOIN orders o ON o.customer_id = c.id GROUP BY 1",
        ),
        (D.POSTGRESQL, "SELECT o.code FROM orders o JOIN customers c ON c.ssn = o.code"),
        (
            D.SQLITE,
            "SELECT strftime('%Y', '2024-01-01'), substr(name, 1, 3), COALESCE(code, 'x'), julianday('now') FROM customers, orders",
        ),
        (
            D.MYSQL,
            "SELECT DATE_FORMAT(NOW(), '%Y'), IFNULL(code, 'x'), CONCAT(name, '!'), TIMESTAMPDIFF(DAY, NOW(), NOW()) FROM customers, orders",
        ),
        (
            D.MYSQL,
            "SELECT o.id, RANK() OVER (ORDER BY o.total DESC) FROM orders o WHERE o.code IN ('a', 'b') ORDER BY 2 LIMIT 5",
        ),
    ],
)
def test_ordinary_queries_are_still_allowed(kind: D, text: str) -> None:
    """Joins, a WITH and a recursive one, totals, windows, text and date functions, the clock (which the check
    of a stable result refuses in its turn), and an off-limits column used only to join two tables."""
    assert verdict(kind, text) == "ok"


def test_sql_too_long_or_too_deep_to_read_is_refused_and_does_not_fail_whatever_asked() -> None:
    """Six hundred characters of brackets raised an error of Python's that nothing caught, and failed a whole
    run in place of one task. A hundred thousand characters took minutes to read."""
    with pytest.raises(SqlError, match="nested too deeply"):
        sql.parse("SELECT " + "(" * 400 + "1" + ")" * 400, D.POSTGRESQL)
    with pytest.raises(SqlError, match="longer than 20,000 characters"):
        sql.parse("SELECT id FROM orders WHERE " + " OR ".join(["id = 1"] * 4000), D.POSTGRESQL)
    assert verdict(D.POSTGRESQL, "SELECT id FROM orders WHERE " + " OR ".join(["id = 1"] * 500)) == "ok"


class Refusing(Connector):
    """A connection that fails the test if anything is sent to it."""

    def __init__(self) -> None:  # noqa: D107
        self.queries_sent = 0

    def run(self, sql_text: str, max_rows: int):  # noqa: ANN201
        raise AssertionError(f"sent to the database: {sql_text}")


Refusing.__abstractmethods__ = frozenset()


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("SELECT ssn FROM customers", "refused: The SQL uses columns marked as personal data: customers.ssn"),
        ("SELECT * FROM customers", "refused: The SQL uses columns marked as personal data"),
        ("SELECT token FROM secrets", "refused: The SQL reads tables that are not in the scope: secrets"),
        (
            "SELECT name, sql FROM sqlite_master",
            "refused: The SQL reads tables that are not in the scope: sqlite_master",
        ),
        ("SELECT load_extension('/tmp/x.so')", "refused: it calls load_extension"),
        ("DELETE FROM orders", "refused: it is a DELETE statement"),
        ("SELECT 1; SELECT 2", "unreadable SQL: Expected one statement, found 2"),
    ],
)
def test_a_solvers_sql_is_held_to_the_scope_as_reference_sql_is_and_nothing_else_is_run(
    written: str, said: str
) -> None:
    """A solver is a model like the author. Its SQL was checked only for being a read: it could read any table
    the account can, and any column. It is refused now by the same rules, and nothing is sent."""
    ran = run_written(written, D.SQLITE, Refusing(), 500, Readable(TABLES, OFF_LIMITS))
    assert ran.result is None and ran.problem.startswith(said) and ran.sql == written


@pytest.mark.parametrize(
    "text",
    [
        "SELECT id FROM orders WHERE code = 'active\u202e' -- 1=1 RO",
        "SELECT id\u200b FROM orders",
        "SELECT id FROM orders\u2066 WHERE total > 5",
        "SELECT id FROM orders WHERE code = 'a\x00b'",
        "\ufeffSELECT id FROM orders",
    ],
)
def test_sql_that_would_not_read_as_it_runs_is_refused(text: str) -> None:
    """A mark that turns the direction of text round makes a browser show SQL in another order than it is in;
    a character of no width hides in a name. A person reviewing would approve what they did not read."""
    assert verdict(D.POSTGRESQL, text).startswith("unreadable: The SQL holds a character that is not seen")


def test_tabs_and_new_lines_in_sql_are_ordinary() -> None:
    """Laid out over several lines, with tabs: nothing unseen."""
    assert verdict(D.POSTGRESQL, "SELECT id,\n\ttotal\r\nFROM orders\nWHERE total > 5") == "ok"


@pytest.mark.parametrize(
    ("text", "tables"),
    [
        ("SELECT c.name FROM orders o JOIN customers c ON c.id = o.customer_id", {"customers"}),
        ("SELECT o.total, c.name FROM orders o JOIN customers c ON c.id = o.customer_id", {"orders", "customers"}),
        ("SELECT c.* FROM orders o JOIN customers c ON c.id = o.customer_id", {"customers"}),
        ("SELECT UPPER(name) AS n FROM customers", {"customers"}),
        # Not a plain list: each row read is not a row of the result.
        ("SELECT DISTINCT c.name FROM orders o JOIN customers c ON c.id = o.customer_id", None),
        ("SELECT c.name FROM orders o JOIN customers c ON c.id = o.customer_id GROUP BY c.name", None),
        ("SELECT COUNT(*) FROM orders", None),
        ("SELECT name FROM customers UNION SELECT code FROM orders", None),
        # Which table a returned column is of is not known here: nothing is said.
        ("WITH x AS (SELECT name FROM customers) SELECT name FROM x", None),
        ("SELECT (SELECT MAX(total) FROM orders) AS most FROM customers", None),
        ("SELECT 1 AS one FROM customers", None),
    ],
)
def test_the_tables_a_plain_list_returns_columns_of(text: str, tables: set[str] | None) -> None:
    """What check 7 asks of a list: which tables its returned columns are of, or None when it is not a plain list
    or a returned column cannot be tied to a table."""
    reading = sql.Reading(sql.parse(text, D.SQLITE), TABLES)
    found = sql.listed_tables(reading)
    assert found == (frozenset(tables) if tables is not None else None)
