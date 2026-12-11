"""Checks of whether tasks still return their results; an edit's kind; a revision made current by re-validation.

Revision: 0016
Follows: 0015
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "data_checks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("build_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("tasks", sa.Integer(), nullable=True),
        sa.Column("requested_at", _TIME, nullable=False),
        sa.Column("claimed_at", _TIME, nullable=True),
        sa.Column("heard_at", _TIME, nullable=True),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.Column("stopped", sa.Text(), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'finished', 'failed')", name="ck_data_checks_status"),
        sa.CheckConstraint("origin IN ('person', 'build')", name="ck_data_checks_origin"),
        sa.ForeignKeyConstraint(
            ["connection_id"], ["connections.id"], name="fk_data_checks_connection_id_connections", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name="fk_data_checks_requested_by_users", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name="fk_data_checks_task_id_tasks", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_data_checks"),
    )
    op.create_index("ix_data_checks_connection_requested", "data_checks", ["connection_id", "requested_at"])
    # One check of a connection at a time: queued or running, which includes one that has gone silent.
    op.create_index(
        "uq_data_checks_one_unfinished",
        "data_checks",
        ["connection_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_table(
        "task_data_checks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("check_id", sa.Uuid(), nullable=False),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("standing", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("changed", postgresql.JSONB(), nullable=False),
        sa.Column("checked_at", _TIME, nullable=False),
        sa.CheckConstraint("standing IN ('answers', 'stale', 'not_checked')", name="ck_task_data_checks_standing"),
        sa.ForeignKeyConstraint(
            ["check_id"], ["data_checks.id"], name="fk_task_data_checks_check_id_data_checks", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["task_revisions.id"],
            name="fk_task_data_checks_revision_id_task_revisions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_task_data_checks"),
        sa.UniqueConstraint("check_id", "revision_id", name="uq_task_data_checks_check_id"),
    )
    op.create_index("ix_task_data_checks_check_id", "task_data_checks", ["check_id"])
    op.create_index("ix_task_data_checks_revision_checked", "task_data_checks", ["revision_id", "checked_at"])

    # Every edit so far is a person's change.
    op.add_column("task_edits", sa.Column("kind", sa.Text(), nullable=False, server_default="edit"))
    op.alter_column("task_edits", "kind", server_default=None)
    op.create_check_constraint("ck_task_edits_kind", "task_edits", "kind IN ('edit', 'revalidation')")
    op.drop_constraint("ck_task_current_why", "task_current", type_="check")
    op.create_check_constraint(
        "ck_task_current_why", "task_current", "why IN ('generated', 'edited', 'restored', 'revalidated')"
    )


def downgrade() -> None:
    # A revision made current by re-validation was made by an edit: it reads as one again.
    op.execute("UPDATE task_current SET why = 'edited' WHERE why = 'revalidated'")
    op.drop_constraint("ck_task_current_why", "task_current", type_="check")
    op.create_check_constraint("ck_task_current_why", "task_current", "why IN ('generated', 'edited', 'restored')")
    op.drop_constraint("ck_task_edits_kind", "task_edits", type_="check")
    op.drop_column("task_edits", "kind")
    op.drop_table("task_data_checks")
    op.drop_table("data_checks")
