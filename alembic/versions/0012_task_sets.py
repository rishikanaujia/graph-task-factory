"""Task sets: working lists of approved tasks of one connection.

Revision: 0012
Follows: 0011
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "task_sets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", _TIME, nullable=False),
        sa.Column("changed_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"], ["connections.id"], name="fk_task_sets_connection_id_connections", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_task_sets_created_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_task_sets"),
        sa.UniqueConstraint("connection_id", "name", name="uq_task_sets_connection_id"),
    )
    op.create_index("ix_task_sets_connection_id", "task_sets", ["connection_id"])
    op.create_table(
        "task_set_items",
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("place", sa.Integer(), nullable=False),
        sa.Column("added_by", sa.Uuid(), nullable=True),
        sa.Column("added_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["set_id"], ["task_sets.id"], name="fk_task_set_items_set_id_task_sets", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name="fk_task_set_items_task_id_tasks", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["added_by"], ["users.id"], name="fk_task_set_items_added_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("set_id", "task_id", name="pk_task_set_items"),
    )
    op.create_index("ix_task_set_items_task_id", "task_set_items", ["task_id"])


def downgrade() -> None:
    op.drop_table("task_set_items")
    op.drop_table("task_sets")
