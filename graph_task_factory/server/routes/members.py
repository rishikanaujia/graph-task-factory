"""A workspace's members: who they are, changing a role, removing one, leaving (docs/platform/P7.md).

Every member sees the list. Owners change a role and remove a member; anyone
may take themselves out. A workspace always has an owner: the rule is in
`server/people.py`, which the admin command uses too.

A person is named here only to the members of a workspace they are in. Asking
about a person who is not a member answers "not found", whether or not there
is such a person.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Response

from graph_task_factory.dal.models import Invitation, Membership, User
from graph_task_factory.server import access, demo, invitations, people
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import InvitationOut, MemberList, MemberOut, MemberRoleRequest

router = APIRouter(prefix="/api/workspaces/{workspace_id}/members", tags=["members"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
_CHANGE = _READ | {403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}}


def _id(text: str) -> uuid.UUID:
    try:
        return uuid.UUID(text)
    except ValueError:
        raise not_found() from None


def _out(user: User, membership: Membership, asking: User) -> MemberOut:
    return MemberOut(
        id=user.id,
        name=user.name,
        email=user.email,
        role=membership.role,
        joined_at=membership.created_at,
        you=user.id == asking.id,
    )


def invitation_out(found: Invitation, names: dict[uuid.UUID, str], at: datetime) -> dict[str, object]:
    return {
        "id": found.id,
        "email": found.email,
        "role": found.role,
        "invited_by": names.get(found.invited_by) if found.invited_by else None,
        "created_at": found.created_at,
        "expires_at": found.expires_at,
        "ended": found.expires_at <= at,
    }


def _list(db: DbDep, workspace: uuid.UUID, asking: User) -> MemberList:
    listed = people.members(db, workspace)
    is_owner = any(u.id == asking.id and m.role == Role.OWNER.value for u, m in listed)
    names = {u.id: u.name or u.email for u, _ in listed}
    at = now()
    return MemberList(
        members=[_out(u, m, asking) for u, m in listed],
        # People who are not members are named to owners only.
        invitations=[InvitationOut(**invitation_out(i, names, at)) for i in invitations.waiting(db, workspace)]
        if is_owner
        else [],
    )


@router.get("", response_model=MemberList, responses=_READ)
def list_members(workspace_id: str, db: DbDep, user: UserDep) -> MemberList:
    """The workspace's members, owners first."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.VIEWER)
    return _list(db, workspace, user)


@router.put("/{user_id}", response_model=MemberList, responses=_CHANGE | {422: {"model": ErrorResponse}})
def change_role(workspace_id: str, user_id: str, body: MemberRoleRequest, db: DbDep, user: UserDep) -> MemberList:
    """Change a member's role. The last owner keeps theirs."""
    workspace = _id(workspace_id)
    access.membership(db, user, workspace, Role.OWNER)
    found = people.member(db, workspace, _id(user_id))
    if found is None:
        # Never adds a person: that is what an invitation is for.
        raise not_found()
    try:
        people.set_member(db, workspace_id=workspace, email=found.email, role=Role(body.role), at=now(), actor=user)
    except people.PeopleError as e:
        raise ApiError(409, "needs_an_owner", f"{e}.") from e
    db.commit()
    return _list(db, workspace, user)


@router.delete("/{user_id}", status_code=204, responses=_CHANGE)
def remove(workspace_id: str, user_id: str, db: DbDep, user: UserDep, settings: SettingsDep) -> Response:
    """Take a member out of the workspace. Owners remove anyone; any member may take themselves out, except
    the demo account, which everyone trying the demo shares."""
    workspace, wanted = _id(workspace_id), _id(user_id)
    # Leaving needs no more than being a member; removing someone else needs an owner.
    access.membership(db, user, workspace, Role.VIEWER if wanted == user.id else Role.OWNER)
    if wanted == user.id and demo.is_demo(settings, user.email):
        raise ApiError(403, "demo_cannot_leave", "The demo account cannot leave its workspace.")
    found = people.member(db, workspace, wanted)
    if found is None:
        raise not_found()
    try:
        people.remove_member(db, workspace_id=workspace, email=found.email, at=now(), actor=user)
    except people.PeopleError as e:
        raise ApiError(409, "needs_an_owner", f"{e}.") from e
    db.commit()
    return Response(status_code=204)
