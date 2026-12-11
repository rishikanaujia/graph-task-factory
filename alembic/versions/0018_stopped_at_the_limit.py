"""A run and an evaluation can end as stopped: at the workspace's limit, to be carried on.

Revision: 0018
Follows: 0017
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

_BEFORE = "status IN ('queued', 'running', 'finished', 'failed', 'cancelled')"
_AFTER = "status IN ('queued', 'running', 'finished', 'failed', 'cancelled', 'stopped')"


def upgrade() -> None:
    for table in ("runs", "evaluations"):
        op.drop_constraint(f"ck_{table}_status", table, type_="check")
        op.create_check_constraint(f"ck_{table}_status", table, _AFTER)


def downgrade() -> None:
    for table in ("runs", "evaluations"):
        # A stopped one kept what it decided and was not carried on: cancelled is what that is without the status.
        status = sa.column("status", sa.Text())
        op.execute(sa.table(table, status).update().where(status == "stopped").values(status="cancelled"))
        op.drop_constraint(f"ck_{table}_status", table, type_="check")
        op.create_check_constraint(f"ck_{table}_status", table, _BEFORE)
