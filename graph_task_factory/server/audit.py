"""Writing the audit log, and reading it (SEC-6).

An entry is added to the same database session as the change it records and is
committed with it: there is never one without the other. Nothing here commits.
Entries are never changed or removed; the database refuses both.

Reading is for a workspace's owners (docs/platform/P7.md): the log names every
member and what each did.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import AuditEntry, User

ADMIN_COMMAND = "admin command"


def record(
    db: Session,
    *,
    at: datetime,
    actor: User | None,
    action: str,
    workspace_id: uuid.UUID | None = None,
    target: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    """Add an entry. `actor` is the signed-in person, or None for a change made with the admin command."""
    db.add(
        AuditEntry(
            at=at,
            workspace_id=workspace_id,
            actor_id=actor.id if actor else None,
            actor=actor.email if actor else ADMIN_COMMAND,
            action=action,
            target=target,
            details=details or {},
        )
    )


# The kinds of thing an entry can be about, each with the starts of the actions that are of it.
# What a page narrows the log by. An action that fits none is of no kind and is still listed.
KINDS: dict[str, tuple[str, ...]] = {
    "members": ("member.", "invitation."),
    "connections": ("connection.",),
    "graph": ("graph.",),
    "runs": ("run.",),
    "evaluations": ("evaluation.",),
    "tasks": ("task.", "tasks.", "task_set."),
    "settings": ("workspace.",),
}


def kind_of(action: str) -> str:
    """Which kind of thing an action is about, or "" for one that fits none."""
    return next((kind for kind, starts in KINDS.items() if action.startswith(starts)), "")


def read(
    db: Session,
    workspace_id: uuid.UUID,
    *,
    kind: str | None = None,
    actor: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AuditEntry], int]:
    """A workspace's entries, newest first, a page at a time, with how many there are for the same filter.

    Only entries of this workspace: one made outside any workspace, such as an
    account being made, is never among them. `since` is included; `until` is not.
    """
    wanted = select(AuditEntry).where(AuditEntry.workspace_id == workspace_id)
    if kind is not None:
        wanted = wanted.where(or_(*(AuditEntry.action.startswith(start, autoescape=True) for start in KINDS[kind])))
    if actor is not None:
        wanted = wanted.where(AuditEntry.actor == actor)
    if since is not None:
        wanted = wanted.where(AuditEntry.at >= since)
    if until is not None:
        wanted = wanted.where(AuditEntry.at < until)
    total = db.scalar(select(func.count()).select_from(wanted.subquery())) or 0
    page = db.scalars(wanted.order_by(AuditEntry.at.desc(), AuditEntry.id).limit(limit).offset(offset))
    return list(page), total


def actors(db: Session, workspace_id: uuid.UUID) -> list[str]:
    """Everyone who has an entry in a workspace's log, by the address each entry kept, in order."""
    found = db.scalars(select(AuditEntry.actor).where(AuditEntry.workspace_id == workspace_id).distinct())
    return sorted(found)
