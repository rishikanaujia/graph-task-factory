"""The caller's account and workspaces."""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from graph_task_factory.dal.models import Membership, Workspace
from graph_task_factory.server import access
from graph_task_factory.server.deps import DbDep, UserDep
from graph_task_factory.server.errors import ErrorResponse, not_found
from graph_task_factory.server.routes.schemas import Account, Me, WorkspaceDetail, WorkspaceSummary

router = APIRouter(prefix="/api", tags=["workspaces"])


@router.get("/me", response_model=Me, responses={401: {"model": ErrorResponse}})
def me(db: DbDep, user: UserDep) -> Me:
    """The signed-in person and every workspace they are a member of, with their role in each."""
    rows = db.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == user.id)
        .order_by(Workspace.name, Workspace.id)
    ).all()
    return Me(
        user=Account.of(user),
        workspaces=[WorkspaceSummary(id=w.id, name=w.name, role=role) for w, role in rows],
    )


@router.get(
    "/workspaces/{workspace_id}",
    response_model=WorkspaceDetail,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def workspace(workspace_id: str, db: DbDep, user: UserDep) -> WorkspaceDetail:
    """One workspace, for a member. Anyone else is told it is not found."""
    try:
        wanted = uuid.UUID(workspace_id)
    except ValueError:
        # An id that is not an id names nothing: the same answer as for any other unknown workspace.
        raise not_found() from None
    member = access.membership(db, user, wanted)
    found = db.get(Workspace, wanted)
    if found is None:
        raise not_found()
    return WorkspaceDetail(id=found.id, name=found.name, role=member.role, created_at=found.created_at)
