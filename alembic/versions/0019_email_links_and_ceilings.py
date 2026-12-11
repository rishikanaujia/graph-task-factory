"""Links sent by email to sign up or reset a password, and a ceiling on a workspace's limit (R15, R16).

Revision: 0019
Follows: 0018
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workspace_cost_settings", sa.Column("ceiling", sa.Numeric(18, 6), nullable=True))
    op.create_check_constraint(
        "ck_workspace_cost_settings_under_the_ceiling",
        "workspace_cost_settings",
        "ceiling IS NULL OR (monthly_limit IS NOT NULL AND monthly_limit <= ceiling)",
    )
    op.create_table(
        "email_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("token_hash", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure", sa.Text(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('sign_up', 'reset')", name="ck_email_links_kind"),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('link', 'notice', 'nothing')", name="ck_email_links_outcome"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_email_links"),
        sa.UniqueConstraint("token_hash", name="uq_email_links_token_hash"),
    )
    op.create_index("ix_email_links_email_created_at", "email_links", ["email", "created_at"])
    op.create_index("ix_email_links_address_created_at", "email_links", ["address", "created_at"])


def downgrade() -> None:
    op.drop_table("email_links")
    op.drop_constraint("ck_workspace_cost_settings_under_the_ceiling", "workspace_cost_settings", type_="check")
    op.drop_column("workspace_cost_settings", "ceiling")
