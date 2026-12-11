"""What a workspace's runs start with.

Revision: 0011
Follows: 0010
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Empty for every workspace that has set nothing: the start form then begins as the installation has it.
    op.add_column(
        "workspace_run_settings",
        sa.Column("run_defaults", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.alter_column("workspace_run_settings", "run_defaults", server_default=None)


def downgrade() -> None:
    op.drop_column("workspace_run_settings", "run_defaults")
