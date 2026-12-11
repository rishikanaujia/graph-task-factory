"""Invitations: an owner makes and withdraws them; the person one names looks at it and accepts it
(docs/platform/P7.md).

Making one answers with the link, once. The link's token is after the `#`, the
part of an address a browser does not send, so it is in no access log; the page
that opens it sends the token in the body of a request to the two routes here
that need no workspace.

Those two are reached without a session, so every token that cannot be used is
answered the same way, and such attempts are counted and refused past a limit.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from graph_task_factory.dal.models import User, Workspace
from graph_task_factory.server import access, identity, invitations
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import AddressDep, DbDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ErrorResponse, not_found
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.auth import keep_session
from graph_task_factory.server.routes.members import invitation_out
from graph_task_factory.server.routes.schemas import (
    Account,
    InvitationAccepted,
    InvitationAcceptRequest,
    InvitationFor,
    InvitationLookRequest,
    InvitationMade,
    InvitationRequest,
)

workspace_router = APIRouter(prefix="/api/workspaces/{workspace_id}/invitations", tags=["members"])
router = APIRouter(prefix="/api/invitations", tags=["members"])

_OWNER = {
    401: {"model": ErrorResponse},
    403: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}
_OPEN = {
    401: {"model": ErrorResponse},
    403: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    429: {"model": ErrorResponse},
}


def _id(text: str) -> uuid.UUID:
    try:
        return uuid.UUID(text)
    except ValueError:
        raise not_found() from None


@workspace_router.post("", response_model=InvitationMade, status_code=201, responses=_OWNER)
def invite(
    workspace_id: str, body: InvitationRequest, db: DbDep, user: UserDep, settings: SettingsDep
) -> InvitationMade:
    """Invite an email address to the workspace. The answer has the link to send, and no later answer does."""
    wanted = _id(workspace_id)
    access.membership(db, user, wanted, Role.OWNER)
    workspace = db.get(Workspace, wanted)
    if workspace is None:
        raise not_found()
    at = now()
    made = invitations.invite(db, settings, workspace, body.email, Role(body.role), actor=user, at=at)
    db.commit()
    names = {user.id: user.name or user.email}
    return InvitationMade(
        **invitation_out(made.invitation, names, at),
        # After the #: a browser keeps that part to itself, so the token reaches no server's log.
        link=f"{settings.public_origin}/invitation#{made.token}",
    )


@workspace_router.delete("/{invitation_id}", status_code=204, responses=_OWNER)
def withdraw(workspace_id: str, invitation_id: str, db: DbDep, user: UserDep) -> Response:
    """Withdraw an invitation that has not been used. Its link then cannot be used."""
    wanted = _id(workspace_id)
    access.membership(db, user, wanted, Role.OWNER)
    if not invitations.withdraw(db, wanted, _id(invitation_id), actor=user, at=now()):
        raise not_found()
    db.commit()
    return Response(status_code=204)


@router.post("/look", response_model=InvitationFor, responses=_OPEN)
def look(body: InvitationLookRequest, db: DbDep, settings: SettingsDep, address: AddressDep) -> InvitationFor:
    """What an invitation is for: which workspace, which address, what role. Changes nothing."""
    found = invitations.find(db, settings, body.token, address, now())
    workspace = db.get(Workspace, found.workspace_id)
    if workspace is None:
        raise invitations.unusable()
    return InvitationFor(
        workspace=workspace.name,
        email=found.email,
        role=found.role,
        expires_at=found.expires_at,
        has_account=db.scalar(select(User.id).where(User.email == found.email)) is not None,
    )


@router.post("/accept", response_model=InvitationAccepted, responses=_OPEN)
def accept(
    body: InvitationAcceptRequest,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    address: AddressDep,
) -> InvitationAccepted:
    """Accept an invitation as the person it names. A person with no account is given one and signed in."""
    at = now()
    found = invitations.find(db, settings, body.token, address, at)
    workspace = db.get(Workspace, found.workspace_id)
    if workspace is None:
        raise invitations.unusable()
    signed_in = identity.session_user(db, settings, request.cookies.get(identity.COOKIE), at)
    user, made = invitations.accept(
        db, settings, found, signed_in=signed_in, name=body.name, password=body.password, at=at
    )
    if made:
        keep_session(
            response,
            settings,
            identity.start_session(db, settings, user, address, request.headers.get("user-agent", ""), at),
        )
    db.commit()
    return InvitationAccepted(
        workspace_id=workspace.id, workspace=workspace.name, role=found.role, user=Account.of(user)
    )
