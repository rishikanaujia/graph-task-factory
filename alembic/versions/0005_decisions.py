"""What people decided about a graph: joins, columns and notes; and what each build applied.

Revision: 0005
Follows: 0004
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def _connection(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["connection_id"], ["connections.id"], name=f"fk_{table}_connection_id_connections", ondelete="CASCADE"
    )


def _person(table: str, column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["users.id"], name=f"fk_{table}_{column}_users", ondelete="SET NULL")


def upgrade() -> None:
    op.add_column("graph_builds", sa.Column("decisions", postgresql.JSONB(), nullable=True))
    op.create_table(
        "join_decisions",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("a_table", sa.Text(), nullable=False),
        sa.Column("a_column", sa.Text(), nullable=False),
        sa.Column("b_table", sa.Text(), nullable=False),
        sa.Column("b_column", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", _TIME, nullable=False),
        sa.CheckConstraint("decision IN ('confirmed', 'rejected', 'added')", name="ck_join_decisions_decision"),
        _connection("join_decisions"),
        _person("join_decisions", "decided_by"),
        sa.PrimaryKeyConstraint(
            "connection_id", "a_table", "a_column", "b_table", "b_column", name="pk_join_decisions"
        ),
    )
    op.create_table(
        "column_decisions",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("column_name", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", _TIME, nullable=False),
        sa.CheckConstraint("decision IN ('excluded', 'included', 'marked')", name="ck_column_decisions_decision"),
        _connection("column_decisions"),
        _person("column_decisions", "decided_by"),
        sa.PrimaryKeyConstraint("connection_id", "table_name", "column_name", name="pk_column_decisions"),
    )
    op.create_table(
        "graph_notes",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("column_name", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("author", sa.Text(), nullable=False),
        sa.Column("changed_at", _TIME, nullable=False),
        _connection("graph_notes"),
        _person("graph_notes", "author_id"),
        sa.PrimaryKeyConstraint("connection_id", "table_name", "column_name", name="pk_graph_notes"),
    )


def downgrade() -> None:
    op.drop_table("graph_notes")
    op.drop_table("column_decisions")
    op.drop_table("join_decisions")
    op.drop_column("graph_builds", "decisions")
