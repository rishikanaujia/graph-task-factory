"""A workspace's audit log, for its owners (docs/platform/P7.md).

Newest first, a page at a time, narrowed by who, by kind of thing and by dates.
Only entries of the workspace asked about are ever returned. There is no route
that changes the log: an entry is written with the change it records, and the
database refuses to alter or remove one.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from graph_task_factory.server import access, audit
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, UserDep
from graph_task_factory.server.errors import ErrorResponse, not_found
from graph_task_factory.server.routes.schemas import AuditEntryOut, AuditPage

router = APIRouter(prefix="/api/workspaces/{workspace_id}/audit", tags=["audit"])

# The most entries in one page, and how many when none is asked for.
MAX_PAGE, PAGE = 200, 50
Kind = Literal["members", "connections", "graph", "runs", "tasks", "settings"]


def _start_of(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


@router.get(
    "",
    response_model=AuditPage,
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def read_audit_log(
    workspace_id: str,
    db: DbDep,
    user: UserDep,
    kind: Annotated[Kind | None, Query()] = None,
    actor: Annotated[str | None, Query(max_length=320)] = None,
    since: Annotated[date | None, Query(description="The first day to include, in UTC.")] = None,
    until: Annotated[date | None, Query(description="The last day to include, in UTC.")] = None,
    offset: Annotated[int, Query(ge=0, le=1_000_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = PAGE,
) -> AuditPage:
    """The workspace's audit log, newest first. Owners only."""
    try:
        workspace = uuid.UUID(workspace_id)
    except ValueError:
        raise not_found() from None
    access.membership(db, user, workspace, Role.OWNER)
    found, total = audit.read(
        db,
        workspace,
        kind=kind,
        actor=actor or None,
        since=_start_of(since) if since else None,
        # The whole of the last day: up to, and not including, the start of the next.
        until=_start_of(until) + timedelta(days=1) if until else None,
        limit=limit,
        offset=offset,
    )
    return AuditPage(
        entries=[
            AuditEntryOut(
                id=e.id,
                at=e.at,
                actor=e.actor,
                action=e.action,
                kind=audit.kind_of(e.action),
                target=e.target,
                details=e.details,
            )
            for e in found
        ],
        total=total,
        actors=audit.actors(db, workspace),
        kinds=list(audit.KINDS),
    )
