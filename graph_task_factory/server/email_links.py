"""Asking for a link by email, and using one: signing up and resetting a password (docs/product/R16.md).

**The answer never says whether an account exists.** Asking records the
request, the same for every address, and sends the worker its id; what is
sent, a link, a note or nothing, is the worker's decision
(`workers/email_links.py`). So asking takes the same time whatever the address.

**A link's token is made by the worker** and is in the mail and nowhere
else; the database holds its hash. A page sends it only in a request's body.
Every token that cannot be used answers the same, and such attempts are
counted with failed sign-ins from the caller's address, as for an invitation.

Using a link: for a sign-up, the account is made with the password chosen,
with a workspace of its own whose spending has a ceiling; for a reset, the
password is changed and every session ends. Either way the person is then
signed in. Nothing here commits but what is said to.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import EmailLink, SignInAttempt, User, Workspace
from graph_task_factory.server import demo, identity, people
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.jobs import Jobs, JobsUnavailable
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils import secrets
from graph_task_factory.utils.email_links import RESET, SIGN_UP
from graph_task_factory.utils.jobs import SEND_EMAIL_LINK

# What a failed attempt on a link is counted under, beside failed sign-ins. Not an address anyone has.
ATTEMPTS = "an email link"
# The longest token looked at. One made here is 43 characters; anything far longer is not one.
MAX_TOKEN = 200
# The longest name taken at sign-up. A name is shown beside what a person did.
MAX_NAME = 200

ASKED = "If that address can be used, a link has been sent to it. It can be used for {minutes} minutes."


def unusable() -> ApiError:
    return ApiError(404, "link_unusable", "This link cannot be used. Ask for another.")


def _not_offered() -> ApiError:
    # As a route that does not exist: an installation that does not offer it says nothing more.
    return ApiError(404, "not_found", "Not found.")


def _cannot_send() -> ApiError:
    return ApiError(503, "links_unavailable", "Links cannot be sent at the moment. Try again shortly.")


def _address_of(email: str) -> str:
    email = identity.normalise_email(email)
    # Not a full check of an address: enough to refuse what is plainly not one, as `people.create_user` does.
    if "@" not in email or email.startswith("@") or email.endswith("@") or len(email) > 320 or " " in email:
        raise ApiError(422, "invalid_email", "That is not an email address.")
    return email


def ask(db: Db, settings: Settings, jobs: Jobs, kind: str, email: str, name: str, address: str, at: datetime) -> str:
    """Record a request for a link and hand it to the worker. Commits. Returns the one answer for any address.

    Refused when the installation does not offer it, when this caller's
    address has asked too often, and when the queue cannot be reached: none of
    which says anything about the address asked for.
    """
    if kind == SIGN_UP and not settings.sign_up or not settings.email_links:
        raise _not_offered()
    email = _address_of(email)
    name = name.strip()
    if kind == SIGN_UP and (not name or len(name) > MAX_NAME or people.unseen_in(name)):
        raise ApiError(
            422, "invalid_name", "Give a name of up to 200 characters, without line breaks or control characters."
        )
    counted = identity.counted_as(address)
    if not identity.one_at_a_time(db, f"address {counted}"):
        db.rollback()
        raise identity.too_many()
    asked = db.scalar(
        select(func.count())
        .select_from(EmailLink)
        .where(EmailLink.address == counted, EmailLink.created_at > at - settings.attempts_window)
    )
    if (asked or 0) >= settings.attempts_per_address:
        db.rollback()
        raise identity.too_many()
    link = EmailLink(
        kind=kind,
        email=email,
        name=name if kind == SIGN_UP else "",
        address=counted,
        created_at=at,
        expires_at=at + timedelta(minutes=settings.email_link_minutes),
        failure="",
    )
    db.add(link)
    db.commit()
    try:
        jobs.send(SEND_EMAIL_LINK, str(link.id))
    except JobsUnavailable:
        db.execute(
            update(EmailLink)
            .where(EmailLink.id == link.id, EmailLink.claimed_at.is_(None))
            .values(claimed_at=at, outcome="nothing", failed_at=at, failure="not queued")
        )
        db.commit()
        raise _cannot_send() from None
    return ASKED.format(minutes=settings.email_link_minutes)


def find(db: Db, settings: Settings, token: str, address: str, at: datetime) -> EmailLink:
    """The link a token names, while it can be used. Raises the one refusal for any token that cannot be, having
    counted the attempt, and commits that count. Raises "too many attempts" before looking, past the limit."""
    if not settings.email_links:
        raise _not_offered()
    counted = identity.counted_as(address)
    if not identity.one_at_a_time(db, f"address {counted}"):
        db.rollback()
        raise identity.too_many()
    failed = identity.recent_failures(db, ATTEMPTS, counted, at - settings.attempts_window)
    if failed.from_address >= settings.attempts_per_address:
        raise identity.too_many()
    found = None
    if 0 < len(token) <= MAX_TOKEN:
        found = db.scalar(select(EmailLink).where(EmailLink.token_hash == secrets.token_hash(token)))
    usable = (
        found is not None
        and found.sent_at is not None
        and found.used_at is None
        and found.replaced_at is None
        and found.expires_at > at
        and (found.kind != SIGN_UP or settings.sign_up)
    )
    if not usable or found is None:
        db.add(SignInAttempt(email=ATTEMPTS, address=counted, at=at, succeeded=False))
        db.commit()
        raise unusable()
    return found


@dataclass(frozen=True)
class Used:
    user: User
    # The workspace a sign-up made; None for a reset.
    workspace: Workspace | None


def use(db: Db, settings: Settings, found: EmailLink, password: str, at: datetime) -> Used:
    """Use a link that `find` gave: make the account and its workspace, or set the new password. Does not
    commit. A password is held to the rules for any password."""
    if len(password) > identity.MAX_PASSWORD:
        raise ApiError(422, "invalid_password", "That password is too long.")
    if len(password) < settings.password_min_length:
        raise ApiError(422, "invalid_password", f"A password needs at least {settings.password_min_length} characters.")
    # Used once: marked with a write that only the first of two uses makes.
    marked = db.execute(
        update(EmailLink)
        .where(EmailLink.id == found.id, EmailLink.used_at.is_(None), EmailLink.replaced_at.is_(None))
        .values(used_at=at)
    )
    if marked.rowcount != 1:
        raise unusable()
    user = db.scalar(select(User).where(User.email == found.email))
    if found.kind == RESET:
        if user is None or user.disabled or demo.is_demo(settings, user.email):
            raise unusable()
        people.set_password(
            db,
            email=user.email,
            password=password,
            min_length=settings.password_min_length,
            at=at,
            by_themselves=True,
        )
        return Used(user, None)
    if user is not None:
        # An account was made for the address after the link was sent: the link is of no more use.
        raise unusable()
    try:
        user = people.create_user(
            db,
            email=found.email,
            name=found.name,
            password=password,
            min_length=settings.password_min_length,
            at=at,
            by_themselves=True,
        )
        workspace = people.create_workspace(
            db, name=f"{found.name}'s workspace", owner_email=user.email, at=at, actor=user
        )
        demo.set_ceiling(db, settings, workspace.id, settings.sign_up_limit, at=at)
    except people.PeopleError as e:
        raise ApiError(422, "invalid_account", f"{e}.") from e
    return Used(user, workspace)
