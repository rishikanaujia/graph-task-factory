"""What a connection offers, and what was chosen from it.

Revision: 0003
Follows: 0002

`connection_catalogues` holds the tables and views a connection's latest
successful test could read. `scopes` holds the ones a workspace chose.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "connection_catalogues",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("read_at", _TIME, nullable=False),
        sa.Column("tables", postgresql.JSONB(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connections.id"],
            name="fk_connection_catalogues_connection_id_connections",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("connection_id", name="pk_connection_catalogues"),
    )
    op.create_table(
        "scopes",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("tables", postgresql.JSONB(), nullable=False),
        sa.Column("changed_by", sa.Uuid(), nullable=True),
        sa.Column("changed_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"], ["connections.id"], name="fk_scopes_connection_id_connections", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["changed_by"], ["users.id"], name="fk_scopes_changed_by_users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("connection_id", name="pk_scopes"),
    )


def downgrade() -> None:
    op.drop_table("scopes")
    op.drop_table("connection_catalogues")
