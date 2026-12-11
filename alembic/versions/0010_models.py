"""What each provider offers, and a workspace's choices about runs.

Revision: 0010
Follows: 0009
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "model_offers",
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("local", sa.Boolean(), nullable=False),
        sa.Column("models", postgresql.JSONB(), nullable=False),
        sa.Column("problem", sa.Text(), nullable=False),
        sa.Column("reported_at", _TIME, nullable=False),
        sa.PrimaryKeyConstraint("provider", name="pk_model_offers"),
    )
    op.create_table(
        "workspace_run_settings",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("role_models", postgresql.JSONB(), nullable=False),
        sa.Column("local_only", sa.Boolean(), nullable=False),
        sa.Column("changed_by", sa.Uuid(), nullable=True),
        sa.Column("changed_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_workspace_run_settings_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], name="fk_workspace_run_settings_changed_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("workspace_id", name="pk_workspace_run_settings"),
    )


def downgrade() -> None:
    op.drop_table("workspace_run_settings")
    op.drop_table("model_offers")
