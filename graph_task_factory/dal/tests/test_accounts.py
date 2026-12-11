"""The services' account on the platform database: made by the owner, it reads and writes rows and nothing more."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from graph_task_factory.dal import accounts
from graph_task_factory.dal.accounts import AccountError
from graph_task_factory.dal.testing import TEST_URL_ENV, database  # noqa: F401

# The fixture is the records' tests' own, imported and then named as an argument.
# ruff: noqa: F811

PASSWORD = "a password for the services' account, made in a test"


@pytest.fixture
def account(database: Engine) -> Iterator[tuple[str, Engine]]:
    """A services' account made for this test, on the test's schema, and an engine that connects as it."""
    name = f"gtf_test_app_{os.getpid()}_{uuid.uuid4().hex[:6]}"
    with database.connect() as conn:
        where = conn.execute(text("SELECT current_schema()")).scalar_one()
    accounts.grant(database, name, PASSWORD, schema=where)
    url = make_url(os.environ[TEST_URL_ENV]).set(username=name, password=PASSWORD)
    engine = create_engine(url, connect_args={"options": f"-csearch_path={where}"})
    try:
        yield name, engine
    finally:
        engine.dispose()
        with database.connect() as conn:
            conn.execute(text(f'DROP OWNED BY "{name}"'))
            conn.execute(text(f'DROP ROLE "{name}"'))
            conn.commit()


def refused(engine: Engine, statement: str) -> str:
    with engine.connect() as conn, pytest.raises(DBAPIError) as failed:
        conn.execute(text(statement))
    return str(failed.value.orig)


def test_the_services_account_reads_and_writes_rows_and_adds_to_the_audit_log(account: tuple[str, Engine]) -> None:
    """What the services do: read a table, add a row and change it, add to the audit log, and take a lock."""
    _, engine = account
    with engine.begin() as conn:
        made = uuid.uuid4()
        conn.execute(text("INSERT INTO workspaces (id, name, created_at) VALUES (:i, 'A', now())"), {"i": made})
        conn.execute(text("UPDATE workspaces SET name = 'B' WHERE id = :i"), {"i": made})
        conn.execute(
            text(
                "INSERT INTO audit_log (id, at, workspace_id, actor, action, target, details) "
                "VALUES (:i, now(), :w, 'someone', 'workspace.created', 'B', '{}')"
            ),
            {"i": uuid.uuid4(), "w": made},
        )
        assert conn.execute(text("SELECT name FROM workspaces WHERE id = :i"), {"i": made}).scalar_one() == "B"
        assert conn.execute(text("SELECT count(*) FROM alembic_version")).scalar_one() == 1
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('gtf attempt x'))"))
        conn.execute(text("DELETE FROM workspaces WHERE id = :i"), {"i": made})


@pytest.mark.parametrize(
    ("statement", "said"),
    [
        ("UPDATE audit_log SET action = 'x'", "permission denied"),
        ("DELETE FROM audit_log", "permission denied"),
        ("TRUNCATE audit_log", "permission denied"),
        ("DELETE FROM usage_lines", "permission denied"),
        ("UPDATE model_prices SET sent = 0", "permission denied"),
        ("ALTER TABLE audit_log DISABLE TRIGGER ALL", "must be owner"),
        ("DROP TABLE audit_log", "must be owner"),
        ("CREATE TABLE gtf_should_not_exist (n int)", "permission denied"),
        ("COPY workspaces FROM PROGRAM 'id'", "permission denied"),
        ("SET session_replication_role = replica", "permission denied"),
        ("CREATE ROLE gtf_should_not_exist", "permission denied"),
        ("ALTER ROLE current_user SUPERUSER", "permission denied"),
    ],
)
def test_the_services_account_cannot_change_the_audit_log_alter_a_table_or_reach_the_machine(
    account: tuple[str, Engine], statement: str, said: str
) -> None:
    """What only the owner or a superuser may do. Each is refused by the database for want of the right, not by
    a trigger that someone with the right could turn off."""
    _, engine = account
    assert said in refused(engine, statement)


def test_only_the_services_account_passes_the_production_check(account: tuple[str, Engine], database: Engine) -> None:
    """Connected as the services' account: nothing. As the tables' owner, who is a superuser here: both said."""
    _, engine = account
    assert accounts.findings(sessionmaker(bind=engine)) == []
    found = accounts.findings(sessionmaker(bind=database))
    assert len(found) == 2 and "as a superuser" in found[0] and "owns its tables" in found[1]

    def unreachable():  # noqa: ANN202
        raise DBAPIError("SELECT 1", {}, Exception("could not connect to gtf:hunter2@db"))

    (said,) = accounts.findings(unreachable)  # type: ignore[arg-type]
    assert said.endswith("(DBAPIError).") and "hunter2" not in said


def test_granting_again_brings_the_account_up_to_date_and_a_bad_name_or_no_password_is_refused(
    account: tuple[str, Engine], database: Engine
) -> None:
    """Run after every migration: twice is once, and a new password takes. A name that is not a plain name,
    the owner's own name, and no password are refused, naming the setting and no password."""
    name, _ = account
    with database.connect() as conn:
        where = conn.execute(text("SELECT current_schema()")).scalar_one()
        owner = conn.execute(text("SELECT current_user")).scalar_one()
    accounts.grant(database, name, PASSWORD, schema=where)
    for bad, said in (
        (name.upper(), "lower-case"),
        ('x"; DROP ROLE postgres; --', "lower-case"),
        (owner, "owns the tables"),
    ):
        with pytest.raises(AccountError, match=said):
            accounts.grant(database, bad, PASSWORD, schema=where)
    with pytest.raises(AccountError, match="GTF_SERVICE_DB_PASSWORD is not set"):
        accounts.grant(database, name, "", schema=where)
