"""The platform database: the migrations make what the models describe, and the audit log cannot be changed."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, delete, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal.db import DatabaseNotConfigured, make_engine
from graph_task_factory.dal.models import AuditEntry, Base, Membership, User, Workspace

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def test_the_migrations_make_exactly_what_the_models_describe(database: Engine) -> None:
    """After every migration has run, comparing the database with the models finds nothing to change."""
    with database.connect() as conn:
        differences = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert differences == []


def test_an_audit_entry_cannot_be_changed_or_removed(db: Session) -> None:
    """The database itself refuses an update, a delete and a truncate of the audit log."""
    db.add(AuditEntry(at=NOW, actor="admin command", action="user.created", target="a@example.com"))
    db.commit()
    for statement in (
        update(AuditEntry).values(action="something else"),
        delete(AuditEntry),
        text("TRUNCATE audit_log"),
    ):
        with pytest.raises(DBAPIError, match="the audit log cannot be changed"):
            db.execute(statement)
        db.rollback()
    assert db.query(AuditEntry).count() == 1


def test_a_role_must_be_one_of_the_three_and_an_email_is_unique(db: Session) -> None:
    """The database refuses a role it does not know and a second account for one address."""
    user = User(email="a@example.com", password_hash="x", name="A", created_at=NOW)
    workspace = Workspace(name="W", created_at=NOW)
    db.add_all([user, workspace])
    db.commit()
    db.add(Membership(workspace_id=workspace.id, user_id=user.id, role="admin", created_at=NOW))
    with pytest.raises(IntegrityError, match="ck_memberships_role"):
        db.commit()
    db.rollback()
    db.add(User(email="a@example.com", password_hash="y", name="Again", created_at=NOW))
    with pytest.raises(IntegrityError, match="uq_users_email"):
        db.commit()
    db.rollback()


def test_no_address_for_the_database_is_said_plainly() -> None:
    """Without GTF_DATABASE_URL there is nothing to connect to."""
    with pytest.raises(DatabaseNotConfigured, match="GTF_DATABASE_URL"):
        make_engine("")
