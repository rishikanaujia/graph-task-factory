"""Edits of a task: what a person asked for, what a revision came from, and which revision was current when.

Revision: 0015
Follows: 0014
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "task_edits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("from_revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("build_id", sa.Uuid(), nullable=False),
        sa.Column("asked", postgresql.JSONB(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("requested_at", _TIME, nullable=False),
        sa.Column("claimed_at", _TIME, nullable=True),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("failed_check", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("checks", postgresql.JSONB(), nullable=False),
        sa.Column("solver_runs", postgresql.JSONB(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'checking', 'passed', 'refused', 'failed')", name="ck_task_edits_status"
        ),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name="fk_task_edits_task_id_tasks", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name="fk_task_edits_requested_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_task_edits"),
    )
    op.create_index("ix_task_edits_task_requested", "task_edits", ["task_id", "requested_at"])
    # One edit of a task at a time: queued or being checked, which includes one that has gone silent.
    op.create_index(
        "uq_task_edits_one_unfinished",
        "task_edits",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'checking')"),
    )

    # A revision now holds what a list shows of it. Every revision so far is a task's first, so its task has them.
    for name in ("title", "shape", "difficulty"):
        op.add_column("task_revisions", sa.Column(name, sa.Text(), nullable=True))
    op.add_column("task_revisions", sa.Column("tables", postgresql.JSONB(), nullable=True))
    op.execute(
        "UPDATE task_revisions r SET title = t.title, shape = t.shape, difficulty = t.difficulty, tables = t.tables "
        "FROM tasks t WHERE t.id = r.task_id"
    )
    for name in ("title", "shape", "difficulty", "tables"):
        op.alter_column("task_revisions", name, nullable=False)
    op.add_column("task_revisions", sa.Column("edit_id", sa.Uuid(), nullable=True))
    op.add_column("task_revisions", sa.Column("made_by", sa.Uuid(), nullable=True))
    op.add_column("task_revisions", sa.Column("refused_before", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("task_revisions", sa.Column("refused_by_solvers", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("task_revisions", sa.Column("left_outline", sa.Boolean(), nullable=False, server_default=sa.false()))
    for name in ("refused_before", "refused_by_solvers", "left_outline"):
        op.alter_column("task_revisions", name, server_default=None)
    op.create_foreign_key(
        "fk_task_revisions_edit_id_task_edits", "task_revisions", "task_edits", ["edit_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "fk_task_revisions_made_by_users", "task_revisions", "users", ["made_by"], ["id"], ondelete="SET NULL"
    )

    op.create_table(
        "task_current",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("was", sa.Integer(), nullable=True),
        sa.Column("why", sa.Text(), nullable=False),
        sa.Column("by", sa.Uuid(), nullable=True),
        sa.Column("at", _TIME, nullable=False),
        sa.CheckConstraint("why IN ('generated', 'edited', 'restored')", name="ck_task_current_why"),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name="fk_task_current_task_id_tasks", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["by"], ["users.id"], name="fk_task_current_by_users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_task_current"),
    )
    op.create_index("ix_task_current_task_at", "task_current", ["task_id", "at"])
    # Every task so far has stood at its first revision since it was made.
    op.execute(
        "INSERT INTO task_current (id, task_id, revision, was, why, by, at) "
        "SELECT gen_random_uuid(), id, 1, NULL, 'generated', NULL, created_at FROM tasks"
    )


def downgrade() -> None:
    op.drop_table("task_current")
    op.drop_constraint("fk_task_revisions_made_by_users", "task_revisions", type_="foreignkey")
    op.drop_constraint("fk_task_revisions_edit_id_task_edits", "task_revisions", type_="foreignkey")
    for name in (
        "left_outline",
        "refused_by_solvers",
        "refused_before",
        "made_by",
        "edit_id",
        "tables",
        "difficulty",
        "shape",
        "title",
    ):
        op.drop_column("task_revisions", name)
    op.drop_table("task_edits")
