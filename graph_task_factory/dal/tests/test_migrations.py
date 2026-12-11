"""A migration over rows that are already there: what it fills in, and that it can be taken back."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, create_engine, text

from alembic import command
from graph_task_factory.dal.testing import TEST_URL_ENV, alembic_config


def _migrated_to(revision: str) -> Iterator[Connection]:
    """A connection on a schema of its own, migrated as far as the revision named."""
    url = os.environ.get(TEST_URL_ENV, "")
    if not url:
        pytest.skip(f"set {TEST_URL_ENV} to run the tests that need the platform database")
    schema = f"gtf_platform_migration_{revision}_{os.getpid()}"
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            config = alembic_config()
            config.attributes["connection"] = conn
            command.upgrade(config, revision)
            yield conn
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
def at_0014() -> Iterator[Connection]:
    yield from _migrated_to("0014")


@pytest.fixture
def at_0015() -> Iterator[Connection]:
    yield from _migrated_to("0015")


def _a_task(conn: Connection) -> uuid.UUID:
    """A task and its first revision as the fourteenth migration's tables hold them."""
    ids = {name: uuid.uuid4() for name in ("workspace", "connection", "run", "row", "task", "revision")}
    at = "2026-12-08T12:00:00+00:00"
    statements = [
        "INSERT INTO workspaces (id, name, created_at) VALUES (:workspace, 'W', :at)",
        "INSERT INTO connections (id, workspace_id, name, type, host, port, database, schema_name, account, "
        "sealed_password, key_fingerprint, encrypted, created_at, changed_at) VALUES (:connection, :workspace, 'C', "
        "'postgresql', 'db.example.com', 5432, 'shop', '', 'reader', 'x', '0123456789abcdef', true, :at, :at)",
        "INSERT INTO runs (id, connection_id, build_id, status, stage, asked, seed, models, found, requested_at, "
        "cancel_requested, stopped) VALUES (:run, :connection, :connection, 'finished', 'working', '{}', 7, '{}', "
        "'{}', :at, false, '')",
        "INSERT INTO run_tasks (id, run_id, place, proposal, title, shape, difficulty, status, question, "
        "failed_check, reason, attempts, advisory, package) VALUES (:row, :run, 1, '{}', 'Orders by region', "
        "'aggregate', 'hard', 'accepted', 'Q?', '', '', '[]', '[]', 'packages/p')",
        "INSERT INTO tasks (id, connection_id, run_id, run_task_id, title, shape, difficulty, tables, "
        "current_revision, created_at) VALUES (:task, :connection, :run, :row, 'Orders by region', 'aggregate', "
        "'hard', '[\"orders\", \"regions\"]', 1, :at)",
        "INSERT INTO task_revisions (id, task_id, number, package, result_hash, snapshot, created_at) "
        "VALUES (:revision, :task, 1, 'packages/p', 'h', 's', :at)",
    ]
    for statement in statements:
        conn.execute(text(statement), {**ids, "at": at})
    return ids["task"]


def test_the_fifteenth_migration_gives_each_revision_its_tasks_facts_and_each_task_its_history(
    at_0014: Connection,
) -> None:
    """A task made before edits existed: its revision takes the task's title, shape, difficulty and tables, and
    the task is recorded as standing at revision 1 since it was made. Taken back, the task is as it was."""
    task = _a_task(at_0014)
    config = alembic_config()
    config.attributes["connection"] = at_0014
    command.upgrade(config, "0015")
    revision = at_0014.execute(
        text(
            "SELECT title, shape, difficulty, tables, edit_id, made_by, refused_before, refused_by_solvers, "
            "left_outline FROM task_revisions WHERE task_id = :task"
        ),
        {"task": task},
    ).one()
    assert tuple(revision) == ("Orders by region", "aggregate", "hard", ["orders", "regions"], None, None, 0, 0, False)
    stood = at_0014.execute(
        text("SELECT revision, was, why, by, at = t.created_at FROM task_current c JOIN tasks t ON t.id = c.task_id")
    ).all()
    assert [tuple(row) for row in stood] == [(1, None, "generated", None, True)]

    command.downgrade(config, "0014")
    kept = at_0014.execute(text("SELECT title, current_revision FROM tasks WHERE id = :task"), {"task": task}).one()
    assert tuple(kept) == ("Orders by region", 1)
    assert at_0014.execute(text("SELECT number, package FROM task_revisions")).all() == [(1, "packages/p")]


def test_the_sixteenth_migration_makes_every_edit_so_far_a_persons_and_is_taken_back(at_0015: Connection) -> None:
    """An edit made before re-validation existed is an edit. Taken back, a revision that re-validation made
    current reads as edited, which is how it was made."""
    config = alembic_config()
    config.attributes["connection"] = at_0015
    # The task is made as the fourteenth migration's tables hold one, then brought forward.
    command.downgrade(config, "0014")
    task = _a_task(at_0015)
    command.upgrade(config, "0015")
    edit = uuid.uuid4()
    at_0015.execute(
        text(
            "INSERT INTO task_edits (id, task_id, from_revision, title, question, sql, build_id, asked, status, "
            "requested_at, failed_check, reason, checks, solver_runs) VALUES (:edit, :task, 1, 'T', 'Q?', "
            "'SELECT 1', :task, '{}', 'refused', '2026-12-09T12:00:00+00:00', 'solvers_agree', 'No.', '[]', '[]')"
        ),
        {"edit": edit, "task": task},
    )
    command.upgrade(config, "0016")
    assert at_0015.execute(text("SELECT kind FROM task_edits")).scalar_one() == "edit"
    at_0015.execute(
        text(
            "INSERT INTO task_current (id, task_id, revision, was, why, at) "
            "VALUES (:id, :task, 2, 1, 'revalidated', '2026-12-09T13:00:00+00:00')"
        ),
        {"id": uuid.uuid4(), "task": task},
    )
    assert at_0015.execute(text("SELECT COUNT(*) FROM data_checks")).scalar_one() == 0
    command.downgrade(config, "0015")
    assert at_0015.execute(text("SELECT why FROM task_current ORDER BY at")).scalars().all() == ["generated", "edited"]
    assert at_0015.execute(text("SELECT status FROM task_edits")).scalar_one() == "refused"


def test_the_seventeenth_migration_is_taken_back_and_made_again(at_0015: Connection) -> None:
    """The ledger's tables and the function that keeps them from being changed go, and come back, whole."""
    config = alembic_config()
    config.attributes["connection"] = at_0015
    command.upgrade(config, "0017")
    at_0015.execute(
        text(
            "INSERT INTO model_prices (id, provider, model, sent, received, from_at, set_by) "
            "VALUES (:id, 'litellm', 'big', 1, 2, '2026-12-09T12:00:00+00:00', 'admin command')"
        ),
        {"id": uuid.uuid4()},
    )
    with pytest.raises(Exception, match="cannot be changed"), at_0015.begin_nested():
        at_0015.execute(text("UPDATE model_prices SET sent = 0"))
    command.downgrade(config, "0016")
    assert at_0015.execute(text("SELECT to_regclass('usage_lines'), to_regclass('model_prices')")).one() == (None, None)
    command.upgrade(config, "0017")
    assert at_0015.execute(text("SELECT COUNT(*) FROM model_prices")).scalar_one() == 0


def test_the_eighteenth_migration_lets_work_end_as_stopped_and_taking_it_back_calls_that_cancelled(
    at_0015: Connection,
) -> None:
    """Before it "stopped" is refused; with it a run can end so; taken back, such a run reads as cancelled."""
    config = alembic_config()
    config.attributes["connection"] = at_0015
    # The run is made as the fourteenth migration's tables hold one, then brought forward.
    command.downgrade(config, "0014")
    _a_task(at_0015)
    command.upgrade(config, "0017")
    stop = text("UPDATE runs SET status = 'stopped'")
    with pytest.raises(Exception, match="ck_runs_status"), at_0015.begin_nested():
        at_0015.execute(stop)
    command.upgrade(config, "0018")
    at_0015.execute(stop)
    command.downgrade(config, "0017")
    assert at_0015.execute(text("SELECT status FROM runs")).scalar_one() == "cancelled"
    command.upgrade(config, "0018")
