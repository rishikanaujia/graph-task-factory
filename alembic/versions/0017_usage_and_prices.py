"""What model work used and cost, the prices it is costed at, and a workspace's monthly limit.

Revision: 0017
Follows: 0016
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)
_MONEY = sa.Numeric(18, 6)


def upgrade() -> None:
    op.create_table(
        "usage_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("unreported", sa.Integer(), nullable=False),
        sa.Column("price_sent", _MONEY, nullable=True),
        sa.Column("price_received", _MONEY, nullable=True),
        sa.Column("cost", _MONEY, nullable=True),
        sa.Column("at", _TIME, nullable=False),
        sa.CheckConstraint("kind IN ('run', 'evaluation', 'edit')", name="ck_usage_lines_kind"),
        sa.PrimaryKeyConstraint("id", name="pk_usage_lines"),
    )
    op.create_index("ix_usage_lines_workspace_at", "usage_lines", ["workspace_id", "at"])
    op.create_index("ix_usage_lines_record", "usage_lines", ["kind", "record_id"])
    op.create_table(
        "model_prices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("sent", _MONEY, nullable=False),
        sa.Column("received", _MONEY, nullable=False),
        sa.Column("from_at", _TIME, nullable=False),
        sa.Column("set_by", sa.Text(), nullable=False),
        sa.CheckConstraint("sent >= 0 AND received >= 0", name="ck_model_prices_not_negative"),
        sa.PrimaryKeyConstraint("id", name="pk_model_prices"),
    )
    op.create_index("ix_model_prices_model_from", "model_prices", ["provider", "model", "from_at"])
    # What was spent is a ledger: a line is added and never changed or removed. A price likewise:
    # a line was costed at it, and it has to go on being what it was.
    op.execute(
        """
        CREATE FUNCTION what_was_spent_is_never_changed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'what was used, and the prices it was costed at, cannot be changed';
        END $$
        """
    )
    for table in ("usage_lines", "model_prices"):
        op.execute(
            f"CREATE TRIGGER {table}_no_change BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION what_was_spent_is_never_changed()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION what_was_spent_is_never_changed()"
        )
    op.create_table(
        "workspace_cost_settings",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("monthly_limit", _MONEY, nullable=True),
        sa.Column("changed_by", sa.Uuid(), nullable=True),
        sa.Column("changed_at", _TIME, nullable=False),
        sa.CheckConstraint(
            "monthly_limit IS NULL OR monthly_limit >= 0", name="ck_workspace_cost_settings_not_negative"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_workspace_cost_settings_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], name="fk_workspace_cost_settings_changed_by_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("workspace_id", name="pk_workspace_cost_settings"),
    )


def downgrade() -> None:
    op.drop_table("workspace_cost_settings")
    op.drop_table("model_prices")
    op.drop_table("usage_lines")
    op.execute("DROP FUNCTION what_was_spent_is_never_changed()")
