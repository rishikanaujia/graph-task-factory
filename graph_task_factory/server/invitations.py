"""Invitations: an owner invites an email address by a link, and the person it names accepts (docs/platform/P7.md).

**The link holds a token; the database holds its hash.** The token is given to
the owner once, in the answer to making the invitation, and is in no answer
after that.

**An invitation is for the address it names.** A person with no account makes
one with that address; a signed-in person accepts only if the address is
theirs. A link that is forwarded or leaks is of no use to anyone else.

**A token that cannot be used answers one way.** Wrong, used, withdrawn and
ended all say "This invitation cannot be used", so that the answer tells a
guesser nothing. Such attempts are counted against the caller's address with
failed sign-ins, and past the same limit they are refused before the token is
looked at.

An invitation is not sent by mail. It proves that a person was given a link by
an owner, not that they own the address. That is the trust the owner chose.
Where links by email are on (docs/product/R16.md), the address's real owner can
take such an account back by resetting its password.

Each change adds its audit entry to the same session. Nothing here commits.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import Invitation, Membership, SignInAttempt, User, Workspace
from graph_task_factory.server import audit, identity, people
from graph_task_factory.server.access import Role
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils import secrets

# What a failed attempt on an invitation is counted under, beside failed sign-ins. Not an address anyone has.
ATTEMPTS = "an invitation"
# The longest token looked at. One made here is 43 characters; anything far longer is not one.
MAX_TOKEN = 200


def unusable() -> ApiError:
    return ApiError(404, "invitation_unusable", "This invitation cannot be used. Ask for another.")


@dataclass(frozen=True)
class Made:
    invitation: Invitation
    # The token for the link. It exists only here and in the link the owner is shown.
    token: str


def waiting(db: Db, workspace_id: uuid.UUID) -> list[Invitation]:
    """A workspace's invitations that are neither used nor withdrawn, newest first. One past its time is among
    them, so that an owner sees it ended."""
    return list(
        db.scalars(
            select(Invitation)
            .where(
                Invitation.workspace_id == workspace_id,
                Invitation.used_at.is_(None),
                Invitation.withdrawn_at.is_(None),
            )
            .order_by(Invitation.created_at.desc(), Invitation.id)
        )
    )


def invite(
    db: Db, settings: Settings, workspace: Workspace, email: str, role: Role, *, actor: User, at: datetime
) -> Made:
    """Invite an address to a workspace. An earlier invitation of the same address is withdrawn by this one."""
    email = identity.normalise_email(email)
    if "@" not in email or email.startswith("@") or email.endswith("@") or len(email) > 320 or " " in email:
        raise ApiError(422, "invalid_invitation", "That is not an email address.")
    already = db.scalar(
        select(Membership.user_id)
        .join(User, User.id == Membership.user_id)
        .where(Membership.workspace_id == workspace.id, User.email == email)
    )
    if already is not None:
        raise ApiError(409, "already_a_member", f"{email} is already a member of this workspace.")
    db.execute(
        update(Invitation)
        .where(
            Invitation.workspace_id == workspace.id,
            Invitation.email == email,
            Invitation.used_at.is_(None),
            Invitation.withdrawn_at.is_(None),
        )
        .values(withdrawn_at=at)
    )
    token = secrets.new_token()
    made = Invitation(
        workspace_id=workspace.id,
        email=email,
        role=role.value,
        token_hash=secrets.token_hash(token),
        invited_by=actor.id,
        created_at=at,
        expires_at=at + timedelta(days=settings.invitation_days),
    )
    try:
        with db.begin_nested():
            db.add(made)
    except IntegrityError as e:
        # Two owners inviting the same address at the same moment: the second is told to look again.
        raise ApiError(409, "already_invited", f"{email} has just been invited. Read the list again.") from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="invitation.created",
        workspace_id=workspace.id,
        target=email,
        details={"role": role.value, "ends": made.expires_at.isoformat()},
    )
    return Made(made, token)


def withdraw(db: Db, workspace_id: uuid.UUID, invitation_id: uuid.UUID, *, actor: User, at: datetime) -> bool:
    """Withdraw an invitation that is still open. False when there is none such in this workspace."""
    found = db.get(Invitation, invitation_id)
    if found is None or found.workspace_id != workspace_id or found.used_at or found.withdrawn_at:
        return False
    found.withdrawn_at = at
    audit.record(
        db,
        at=at,
        actor=actor,
        action="invitation.withdrawn",
        workspace_id=workspace_id,
        target=found.email,
        details={"role": found.role},
    )
    return True


def _refuse_past_the_limit(db: Db, settings: Settings, address: str, at: datetime) -> None:
    # As for a sign-in: tokens tried together from one address are counted one at a time, and one that finds
    # another under way is refused at once rather than waiting.
    if not identity.one_at_a_time(db, f"address {address}"):
        db.rollback()
        raise identity.too_many()
    failed = identity.recent_failures(db, ATTEMPTS, address, at - settings.attempts_window)
    if failed.from_address >= settings.attempts_per_address:
        raise identity.too_many()


def find(db: Db, settings: Settings, token: str, address: str, at: datetime) -> Invitation:
    """The open invitation a token names. Raises the one refusal for any token that cannot be used, having
    counted the attempt, and commits that count. Raises "too many attempts" before looking, past the limit."""
    address = identity.counted_as(address)
    _refuse_past_the_limit(db, settings, address, at)
    found = None
    if 0 < len(token) <= MAX_TOKEN:
        found = db.scalar(select(Invitation).where(Invitation.token_hash == secrets.token_hash(token)))
    usable = found is not None and found.used_at is None and found.withdrawn_at is None and found.expires_at > at
    if not usable or found is None:
        db.add(SignInAttempt(email=ATTEMPTS, address=address, at=at, succeeded=False))
        db.commit()
        raise unusable()
    return found


def accept(
    db: Db,
    settings: Settings,
    found: Invitation,
    *,
    signed_in: User | None,
    name: str,
    password: str,
    at: datetime,
) -> tuple[User, bool]:
    """Accept an invitation as the person it names. Returns that person, and whether their account was made now.

    Signed in: the address must be theirs. Not signed in: an address with an
    account must sign in first, and one without gets an account, with a name
    and a password under the same rules as any. A person who is already a
    member keeps the role they have. Does not commit.
    """
    made = False
    if signed_in is not None:
        if signed_in.email != found.email:
            raise ApiError(403, "invitation_for_another", "This invitation is for another email address.")
        user = signed_in
    else:
        user = db.scalar(select(User).where(User.email == found.email))
        if user is not None:
            raise ApiError(401, "sign_in_first", f"There is an account for {found.email}. Sign in to accept.")
        if len(password) > identity.MAX_PASSWORD:
            raise ApiError(422, "invalid_account", "That password is too long.")
        try:
            account = {"email": found.email, "name": name, "password": password}
            least = settings.password_min_length
            user = people.create_user(db, **account, min_length=least, at=at, by_themselves=True)
        except people.PeopleError as e:
            raise ApiError(422, "invalid_account", f"{e}.") from e
        made = True
    # Used once: marked with a write that only the first of two acceptances makes.
    marked = db.execute(
        update(Invitation)
        .where(Invitation.id == found.id, Invitation.used_at.is_(None), Invitation.withdrawn_at.is_(None))
        .values(used_at=at)
    )
    if marked.rowcount != 1:
        raise unusable()
    if db.get(Membership, (found.workspace_id, user.id)) is None:
        people.set_member(
            db, workspace_id=found.workspace_id, email=user.email, role=Role(found.role), at=at, actor=user
        )
    audit.record(
        db,
        at=at,
        actor=user,
        action="invitation.accepted",
        workspace_id=found.workspace_id,
        target=user.email,
        details={"role": found.role, "account_made": made},
    )
    return user, made
