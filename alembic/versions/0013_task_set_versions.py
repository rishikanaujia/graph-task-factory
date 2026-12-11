"""Frozen versions of task sets.

Revision: 0013
Follows: 0012

A version is written once. A trigger refuses to update a version or one of its
tasks, as the first migration does for the audit log. Deleting is left to the
database's own cascades: a version goes when its connection goes, and at no
other time, which the application sees to by refusing to delete a set that has
one.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "task_set_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("set_name", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("task_count", sa.Integer(), nullable=False),
        sa.Column("frozen_by", sa.Uuid(), nullable=True),
        sa.Column("frozen_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["set_id"], ["task_sets.id"], name="fk_task_set_versions_set_id_task_sets", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["frozen_by"], ["users.id"], name="fk_task_set_versions_frozen_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_task_set_versions"),
        sa.UniqueConstraint("set_id", "number", name="uq_task_set_versions_set_id"),
    )
    op.create_index("ix_task_set_versions_set_id", "task_set_versions", ["set_id"])
    op.create_table(
        "task_set_version_items",
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("place", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("result_hash", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("shape", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.Text(), nullable=False),
        sa.Column("data_state", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["task_set_versions.id"],
            name="fk_task_set_version_items_version_id_task_set_versions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name="fk_task_set_version_items_task_id_tasks", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["task_revisions.id"],
            name="fk_task_set_version_items_revision_id_task_revisions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("version_id", "place", name="pk_task_set_version_items"),
    )
    op.create_index("ix_task_set_version_items_task_id", "task_set_version_items", ["task_id"])
    # Two functions, one for each table: a function that names a column is checked against the table it runs on.
    op.execute(
        """
        CREATE FUNCTION frozen_version_is_never_changed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            -- The one change allowed is the database's own, when the person who froze a version is
            -- deleted: who it was is then unknown, and the version is otherwise as it was.
            IF NEW.frozen_by IS NULL AND (to_jsonb(NEW) - 'frozen_by') = (to_jsonb(OLD) - 'frozen_by') THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'a frozen version cannot be changed';
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION frozen_version_task_is_never_changed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'a frozen version cannot be changed';
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER task_set_versions_no_change BEFORE UPDATE ON task_set_versions "
        "FOR EACH ROW EXECUTE FUNCTION frozen_version_is_never_changed()"
    )
    op.execute(
        "CREATE TRIGGER task_set_version_items_no_change BEFORE UPDATE ON task_set_version_items "
        "FOR EACH ROW EXECUTE FUNCTION frozen_version_task_is_never_changed()"
    )


def downgrade() -> None:
    op.drop_table("task_set_version_items")
    op.drop_table("task_set_versions")
    op.execute("DROP FUNCTION frozen_version_is_never_changed()")
    op.execute("DROP FUNCTION frozen_version_task_is_never_changed()")
