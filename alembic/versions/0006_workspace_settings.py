"""A workspace's settings: how personal data is recognised and handled.

Revision: 0006
Follows: 0005

A workspace with no row has the defaults, so nothing is filled in here.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspace_settings",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("detect_personal_data", sa.Boolean(), nullable=False),
        sa.Column("personal_data_words", postgresql.JSONB(), nullable=False),
        sa.Column("personal_data_by_values", sa.Boolean(), nullable=False),
        sa.Column("hide_personal_data_names", sa.Boolean(), nullable=False),
        sa.Column("personal_data_join_keys", sa.Boolean(), nullable=False),
        sa.Column("changed_by", sa.Uuid(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_workspace_settings_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], name="fk_workspace_settings_changed_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("workspace_id", name="pk_workspace_settings"),
    )


def downgrade() -> None:
    op.drop_table("workspace_settings")
