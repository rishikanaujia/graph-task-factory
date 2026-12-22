"""What people decided about a code column's description: a pair the graph links, rejected (R17).

Revision: 0020
Follows: 0019
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "description_decisions",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("code_column", sa.Text(), nullable=False),
        sa.Column("description_column", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("decision IN ('rejected')", name="ck_description_decisions_decision"),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connections.id"],
            name="fk_description_decisions_connection_id_connections",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name="fk_description_decisions_decided_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint(
            "connection_id", "table_name", "code_column", "description_column", name="pk_description_decisions"
        ),
    )


def downgrade() -> None:
    op.drop_table("description_decisions")
