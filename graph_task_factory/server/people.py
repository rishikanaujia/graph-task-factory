"""Making people and workspaces, and changing who is in a workspace.

The admin command and the members routes (slice P7) call the same functions, so
that the rule that a workspace always has an owner is written once. Each change adds its
audit entry to the same session. Nothing here commits: the caller does, so the
change and its entry are saved together or not at all.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import Invitation, Membership, Session, User, Workspace
from graph_task_factory.server import audit
from graph_task_factory.server.access import Role
from graph_task_factory.server.identity import normalise_email  # noqa: F401 - also used by the admin command
from graph_task_factory.utils import secrets

_UNSEEN = re.compile("[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


def unseen_in(name: str) -> bool:
    """Whether a name holds a line break, a control character or a mark that turns the order of text round."""
    return _UNSEEN.search(name) is not None


class PeopleError(Exception):
    """A change that was refused. The message says why, for the person who asked."""


def _user(db: Db, email: str) -> User:
    user = db.scalar(select(User).where(User.email == normalise_email(email)))
    if user is None:
        raise PeopleError(f"No account for {normalise_email(email)}")
    return user


def create_user(
    db: Db,
    *,
    email: str,
    name: str,
    password: str,
    min_length: int,
    at: datetime,
    actor: User | None = None,
    by_themselves: bool = False,
) -> User:
    """Make an account. `by_themselves` is for a person accepting an invitation: the entry then names them
    as who did it, and not the admin command."""
    email = normalise_email(email)
    # Not a full check of an address: enough to refuse what is plainly not one.
    if "@" not in email or email.startswith("@") or email.endswith("@") or len(email) > 320 or " " in email:
        raise PeopleError("That is not an email address")
    if len(password) < min_length:
        raise PeopleError(f"A password needs at least {min_length} characters")
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise PeopleError(f"There is already an account for {email}")
    name = name.strip()
    if _UNSEEN.search(name):
        # A name is shown beside what a person did. One that holds a line break, or a mark that turns the
        # order of text round, could make it read as something else beside another person's name.
        raise PeopleError(
            "A name cannot hold line breaks, control characters or marks that change the direction of text"
        )
    user = User(email=email, name=name or email, password_hash=secrets.hash_password(password), created_at=at)
    db.add(user)
    db.flush()
    audit.record(db, at=at, actor=user if by_themselves else actor, action="user.created", target=email)
    return user


def disable_user(db: Db, *, email: str, at: datetime, actor: User | None = None) -> User:
    """Stop a person signing in, and end every session they have."""
    user = _user(db, email)
    user.disabled = True
    db.execute(delete(Session).where(Session.user_id == user.id))
    audit.record(db, at=at, actor=actor, action="user.disabled", target=user.email)
    return user


def set_password(
    db: Db,
    *,
    email: str,
    password: str,
    min_length: int,
    at: datetime,
    actor: User | None = None,
    by_themselves: bool = False,
) -> User:
    """Give a person a new password and end every session they have.

    For a person who has forgotten theirs: by the admin command, or by a link
    sent to their address (docs/product/R16.md). `by_themselves` is for the
    second: the entry then names them as who did it, and not the admin command.
    """
    user = _user(db, email)
    if len(password) < min_length:
        raise PeopleError(f"A password needs at least {min_length} characters")
    user.password_hash = secrets.hash_password(password)
    db.execute(delete(Session).where(Session.user_id == user.id))
    audit.record(db, at=at, actor=user if by_themselves else actor, action="user.password_set", target=user.email)
    return user


def create_workspace(db: Db, *, name: str, owner_email: str, at: datetime, actor: User | None = None) -> Workspace:
    """A workspace always starts with an owner."""
    owner = _user(db, owner_email)
    if not name.strip():
        raise PeopleError("A workspace needs a name")
    workspace = Workspace(name=name.strip(), created_at=at)
    db.add(workspace)
    db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=owner.id, role=Role.OWNER.value, created_at=at))
    audit.record(
        db,
        at=at,
        actor=actor,
        action="workspace.created",
        workspace_id=workspace.id,
        target=workspace.name,
        details={"owner": owner.email},
    )
    return workspace


def _other_owners(db: Db, workspace_id: uuid.UUID, user_id: uuid.UUID) -> int:
    """How many owners the workspace has besides this person.

    The workspace's row is locked first, so that two owners who each demote or
    remove the other at the same moment are taken one after the other, and the
    second is refused.
    """
    db.execute(select(Workspace.id).where(Workspace.id == workspace_id).with_for_update())
    return int(
        db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(
                Membership.workspace_id == workspace_id,
                Membership.role == Role.OWNER.value,
                Membership.user_id != user_id,
            )
        )
        or 0
    )


def _withdraw_invitations_of(
    db: Db, workspace_id: uuid.UUID, user: User, at: datetime, actor: User | None, why: str
) -> None:
    """Withdraw the open invitations a person made to a workspace, each with its audit entry.

    Only an owner invites. An invitation made by someone who is no longer one
    would otherwise still let in whoever holds its link, as the role it names:
    a former owner could keep one for an address of their own.
    """
    still_open = db.scalars(
        select(Invitation).where(
            Invitation.workspace_id == workspace_id,
            Invitation.invited_by == user.id,
            Invitation.used_at.is_(None),
            Invitation.withdrawn_at.is_(None),
        )
    )
    for invitation in still_open:
        invitation.withdrawn_at = at
        audit.record(
            db,
            at=at,
            actor=actor,
            action="invitation.withdrawn",
            workspace_id=workspace_id,
            target=invitation.email,
            details={"role": invitation.role, "because": why},
        )


def set_member(
    db: Db, *, workspace_id: uuid.UUID, email: str, role: Role, at: datetime, actor: User | None = None
) -> Membership:
    """Add a person to a workspace, or change their role there. The last owner keeps the owner role."""
    if db.get(Workspace, workspace_id) is None:
        raise PeopleError(f"No workspace {workspace_id}")
    user = _user(db, email)
    found = db.get(Membership, (workspace_id, user.id))
    if found is None:
        found = Membership(workspace_id=workspace_id, user_id=user.id, role=role.value, created_at=at)
        db.add(found)
        audit.record(
            db,
            at=at,
            actor=actor,
            action="member.added",
            workspace_id=workspace_id,
            target=user.email,
            details={"role": role.value},
        )
        return found
    if found.role == role.value:
        return found
    if found.role == Role.OWNER.value and not _other_owners(db, workspace_id, user.id):
        raise PeopleError("A workspace needs an owner: make someone else an owner first")
    was, found.role = found.role, role.value
    if was == Role.OWNER.value:
        _withdraw_invitations_of(db, workspace_id, user, at, actor, "the person who made it is no longer an owner")
    audit.record(
        db,
        at=at,
        actor=actor,
        action="member.role_changed",
        workspace_id=workspace_id,
        target=user.email,
        details={"from": was, "to": role.value},
    )
    return found


def remove_member(db: Db, *, workspace_id: uuid.UUID, email: str, at: datetime, actor: User | None = None) -> None:
    """Take a person out of a workspace. The last owner cannot be removed."""
    user = _user(db, email)
    found = db.get(Membership, (workspace_id, user.id))
    if found is None:
        raise PeopleError(f"{user.email} is not a member of that workspace")
    if found.role == Role.OWNER.value and not _other_owners(db, workspace_id, user.id):
        raise PeopleError("A workspace needs an owner: make someone else an owner first")
    db.delete(found)
    _withdraw_invitations_of(db, workspace_id, user, at, actor, "the person who made it was removed")
    audit.record(
        db,
        at=at,
        actor=actor,
        action="member.removed",
        workspace_id=workspace_id,
        target=user.email,
        details={"role": found.role},
    )


def members(db: Db, workspace_id: uuid.UUID) -> list[tuple[User, Membership]]:
    """A workspace's members, owners first, then by name."""
    order = {Role.OWNER.value: 0, Role.EDITOR.value: 1, Role.VIEWER.value: 2}
    rows = db.execute(
        select(User, Membership)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.workspace_id == workspace_id)
    ).all()
    return sorted(
        ((u, m) for u, m in rows), key=lambda row: (order.get(row[1].role, 9), row[0].name.lower(), row[0].email)
    )


def member(db: Db, workspace_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
    """A person, if they are a member of the workspace. None otherwise, whether or not there is such a person."""
    if db.get(Membership, (workspace_id, user_id)) is None:
        return None
    return db.get(User, user_id)
