"""The command line's `schema` command, run against a SQLite file."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from graph_task_factory.engine import cli


def test_schema_prints_a_summary_and_one_line_per_table(shop_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Counts of tables, views, columns and keys, then each table with its keys."""
    assert cli.main(["schema", "--type", "sqlite", "--database", str(shop_path)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "3 tables, 1 views, 18 columns, 3 with a primary key, 2 declared foreign keys" in out
    assert "active_customers (view)" in out
    assert "pk(order_id, line_no) fk(customer_id -> customers)" in out


def test_schema_can_list_columns(shop_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--columns adds each column with its data type and native type."""
    cli.main(["schema", "--type", "sqlite", "--database", str(shop_path), "--columns"])
    out = capsys.readouterr().out
    assert "customer_name  text  [VARCHAR(80)] not null" in out
    assert "payload  other  [JSON]" in out


def test_schema_as_json_is_the_schema_model(shop_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--json prints the schema as data a program can read."""
    cli.main(["schema", "--type", "sqlite", "--database", str(shop_path), "--json", "--exact-counts"])
    data = json.loads(capsys.readouterr().out)
    assert data["database_type"] == "sqlite"
    orders = next(t for t in data["tables"] if t["name"] == "orders")
    assert orders["primary_key"] == ["order_id", "line_no"]
    assert (orders["row_count"], orders["row_count_exact"]) == (3, True)


def test_a_failure_is_reported_on_stderr_with_exit_code_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A database that cannot be opened: a one-line error, nothing on stdout, exit 1."""
    code = cli.main(["schema", "--type", "sqlite", "--database", str(tmp_path / "missing.sqlite")])
    captured = capsys.readouterr()
    assert code == cli.EXIT_FAILED
    assert captured.out == ""
    assert captured.err.startswith("error: No SQLite database file")


def test_there_is_no_password_argument() -> None:
    """A password can never be given on the command line, where others could see it."""
    with pytest.raises(SystemExit) as raised:
        cli.main(["schema", "--type", "mysql", "--database", "dw", "--password", "x"])
    assert raised.value.code == cli.EXIT_USAGE


def test_the_password_is_read_from_the_environment_and_not_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The password comes from GTF_DB_PASSWORD; a failed connection does not echo it."""
    monkeypatch.setenv(cli.PASSWORD_ENV, "hunter2-secret")
    code = cli.main(
        ["schema", "--type", "mysql", "--host", "127.0.0.1", "--port", "1", "--database", "dw", "--user", "u"]
    )
    captured = capsys.readouterr()
    assert code == cli.EXIT_FAILED
    assert "hunter2-secret" not in captured.out + captured.err


def test_test_says_what_a_connection_can_read_and_whether_it_can_write(
    shop_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`test` on a database that opens: the counts, the version, the write warning, exit 0."""
    assert cli.main(["test", "--type", "sqlite", "--database", str(shop_path)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "ok         Connected. 3 tables and 1 view can be read." in out
    assert "encrypted  not known" in out
    assert "can write  yes. The file can be written" in out
    assert "an account that can only read is the stronger guarantee" in out


def test_test_reports_a_database_that_cannot_be_used(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`test` on a file that is not there: the reason on stdout and as JSON, exit 1, and no traceback."""
    missing = str(tmp_path / "missing.sqlite")
    assert cli.main(["test", "--type", "sqlite", "--database", missing]) == cli.EXIT_FAILED
    assert "FAILED     No SQLite database file" in capsys.readouterr().out
    assert cli.main(["test", "--type", "sqlite", "--database", missing, "--json"]) == cli.EXIT_FAILED
    data = json.loads(capsys.readouterr().out)
    assert data["outcome"] == "not_found" and data["tables"] is None and data["write_access"] is None
