"""Accepted tasks as records of their own, their revisions, and reviews.

Revision: 0008
Follows: 0007

A task accepted before this migration has a row in `run_tasks` and a package
on disk. Each gets its task and its first revision here. The hash of its
expected result is in its package and was not kept elsewhere, so it is left
unrecorded for those: a figure not known is not made up.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    tasks = op.create_table(
        "tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("run_task_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("shape", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.Text(), nullable=False),
        sa.Column("tables", postgresql.JSONB(), nullable=False),
        sa.Column("current_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"], ["connections.id"], name="fk_tasks_connection_id_connections", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], name="fk_tasks_run_id_runs", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["run_task_id"], ["run_tasks.id"], name="fk_tasks_run_task_id_run_tasks", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tasks"),
        sa.UniqueConstraint("run_task_id", name="uq_tasks_run_task_id"),
    )
    op.create_index("ix_tasks_connection_created", "tasks", ["connection_id", "created_at"])
    revisions = op.create_table(
        "task_revisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("package", sa.Text(), nullable=False),
        sa.Column("result_hash", sa.Text(), nullable=True),
        sa.Column("snapshot", sa.Text(), nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name="fk_task_revisions_task_id_tasks", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_task_revisions"),
        sa.UniqueConstraint("task_id", "number", name="uq_task_revisions_task_id"),
    )
    op.create_index("ix_task_revisions_task_id", "task_revisions", ["task_id"])
    op.create_table(
        "task_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", _TIME, nullable=False),
        sa.CheckConstraint("decision IN ('approved', 'rejected')", name="ck_task_reviews_decision"),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["task_revisions.id"],
            name="fk_task_reviews_revision_id_task_revisions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name="fk_task_reviews_reviewed_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_task_reviews"),
        sa.UniqueConstraint("revision_id", "number", name="uq_task_reviews_revision_id"),
    )
    op.create_index("ix_task_reviews_revision_number", "task_reviews", ["revision_id", "number"])

    # Tasks accepted before now: one task and its first revision for each.
    accepted = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT t.id, t.run_id, r.connection_id, t.title, t.shape, t.difficulty, t.package, "
                "t.proposal -> 'outline' -> 'tables' AS tables, coalesce(t.decided_at, r.requested_at) AS at, "
                "coalesce(b.snapshot, '') AS snapshot "
                "FROM run_tasks t JOIN runs r ON r.id = t.run_id LEFT JOIN graph_builds b ON b.id = r.build_id "
                "WHERE t.status = 'accepted' AND t.package IS NOT NULL"
            )
        )
        .mappings()
        .all()
    )
    made = [{"row": row, "task": uuid.uuid4(), "revision": uuid.uuid4()} for row in accepted]
    if made:
        op.bulk_insert(
            tasks,
            [
                {
                    "id": m["task"],
                    "connection_id": m["row"]["connection_id"],
                    "run_id": m["row"]["run_id"],
                    "run_task_id": m["row"]["id"],
                    "title": m["row"]["title"],
                    "shape": m["row"]["shape"],
                    "difficulty": m["row"]["difficulty"],
                    "tables": m["row"]["tables"] or [],
                    "current_revision": 1,
                    "created_at": m["row"]["at"],
                }
                for m in made
            ],
        )
        op.bulk_insert(
            revisions,
            [
                {
                    "id": m["revision"],
                    "task_id": m["task"],
                    "number": 1,
                    "package": m["row"]["package"],
                    "result_hash": None,
                    "snapshot": m["row"]["snapshot"],
                    "created_at": m["row"]["at"],
                }
                for m in made
            ],
        )


def downgrade() -> None:
    op.drop_table("task_reviews")
    op.drop_table("task_revisions")
    op.drop_table("tasks")
