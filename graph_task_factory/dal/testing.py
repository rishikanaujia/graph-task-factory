"""Fixtures for tests that need the platform database.

They run against a real PostgreSQL, named by GTF_TEST_DATABASE_URL, and are
skipped with that reason when it is not set. For the test session a schema is
made, the migrations are run in it (so every test also tests the migrations),
and it is dropped at the end. Each test then works inside a transaction that is
rolled back, so no test sees another's rows.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from alembic import command

TEST_URL_ENV = "GTF_TEST_DATABASE_URL"
REPOSITORY = Path(__file__).resolve().parents[2]


def alembic_config() -> Config:
    config = Config(str(REPOSITORY / "alembic.ini"))
    config.set_main_option("script_location", str(REPOSITORY / "alembic"))
    return config


@pytest.fixture(scope="session")
def database() -> Iterator[Engine]:
    """An engine on a schema made and migrated for this test session."""
    url = os.environ.get(TEST_URL_ENV, "")
    if not url:
        pytest.skip(f"set {TEST_URL_ENV} to run the tests that need the platform database")
    schema = f"gtf_platform_test_{os.getpid()}"
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    # Every connection of this engine works in the schema and nowhere else.
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        config = alembic_config()
        with engine.begin() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
def db(database: Engine) -> Iterator[Session]:
    """A session whose work is rolled back when the test ends, commits included."""
    with database.connect() as conn:
        outer = conn.begin()
        # A commit by the code under test ends a savepoint, not the outer transaction.
        session = Session(conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
        try:
            yield session
        finally:
            session.close()
            outer.rollback()


@pytest.fixture
def session_factory(db: Session) -> sessionmaker[Session]:
    """Makes further sessions inside the test's transaction, for code that opens and commits its own.

    They share the test's connection, so each sees what the others committed and
    all of it is rolled back with the test. An object the test already holds is
    not refreshed by another session's write: call `db.refresh` on it.
    """
    return sessionmaker(bind=db.get_bind(), join_transaction_mode="create_savepoint", expire_on_commit=False)
