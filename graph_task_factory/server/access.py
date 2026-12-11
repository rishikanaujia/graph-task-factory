"""Who may do what in a workspace (ACC-2, ACC-3).

Everything belongs to a workspace, and every route under one goes through
`membership`. A person who is not a member is told "not found", the same as for
a workspace that does not exist, so that neither can be told from the other.

    viewer   sees everything in the workspace
    editor   also adds and changes connections, scopes, builds, runs and tasks, and reviews
    owner    also manages members, settings and the workspace itself
"""

from __future__ import annotations

import uuid
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import Membership, User
from graph_task_factory.server.errors import ApiError, not_found


class Role(StrEnum):
    VIEWER = "viewer"
    EDITOR = "editor"
    OWNER = "owner"

    def allows(self, needed: Role) -> bool:
        """Whether a person with this role may do what needs `needed`."""
        return _RANK[self] >= _RANK[needed]


_RANK = {Role.VIEWER: 0, Role.EDITOR: 1, Role.OWNER: 2}


def membership(db: Db, user: User, workspace_id: uuid.UUID, needed: Role = Role.VIEWER) -> Membership:
    """The caller's membership of a workspace, if their role allows what is asked.

    Raises "not found" for a workspace they are not in, and "not allowed" for
    one they are in with too low a role: a member already knows it exists.
    """
    found = db.scalar(select(Membership).where(Membership.workspace_id == workspace_id, Membership.user_id == user.id))
    if found is None:
        raise not_found()
    if not Role(found.role).allows(needed):
        raise ApiError(403, "not_allowed", f"This needs the {needed.value} role in the workspace.")
    return found
