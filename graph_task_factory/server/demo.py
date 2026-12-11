"""The demo account: "Try the demo" on the sign-in page, and making the account (docs/product/R15.md).

The demo account's email address is `GTF_DEMO_ACCOUNT`. It has a long random
password that nobody is told, so the only way into it is `sign_in` here, which
needs no password. No answer of the API holds a password, the demo's included.

**It fails closed.** A session is started only while all of these hold:
the account exists and is not disabled; it is a member of a workspace and
the owner of none, so that an owner's account named by mistake is never given
away; and every workspace it is in has a ceiling on spending, so that a public
account cannot spend without a bound.

Sessions started for it from one caller's address are counted, and refused
past the limit for failed sign-ins from one address, so that pressing the
button in a loop cannot fill the sessions table.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import cost
from graph_task_factory.dal.models import Membership, Session, User, Workspace
from graph_task_factory.server import audit, connections, identity, people
from graph_task_factory.server.access import Role
from graph_task_factory.server.errors import ApiError, not_found
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils import secrets

# R12's demo database, as `deploy/setup.sh --demo` and the Compose profile make it. Its account and password
# are published on purpose (docs/RUNNING.md): the database is made up and reachable only inside Docker.
DEMO_DB = {
    "name": "Demo shop",
    "type": "postgresql",
    "host": "demo-db",
    "port": 5432,
    "database": "shop",
    "schema_name": "public",
    "account": "reader",
    "password": "demo-reader",  # noqa: S106  (published; see the comment above)
    "encrypted": False,
}


# The most demo sessions started in one window from everywhere together. One caller's address is held by the
# limit for failed sign-ins; this holds a caller with many addresses (an IPv6 network has billions). A guess:
# far more than people trying the demo at once, far fewer than would trouble the sessions table.
DEMO_SESSIONS_PER_WINDOW = 500


def unavailable() -> ApiError:
    return ApiError(503, "demo_unavailable", "The demo is not available at the moment.")


def is_demo(settings: Settings, email: str) -> bool:
    """Whether an address is the demo account's."""
    return bool(settings.demo_account) and identity.normalise_email(email) == settings.demo_account


def ready(db: Db, settings: Settings) -> User | None:
    """The demo account, when it may be signed in to now; None when it may not, for any reason."""
    if not settings.demo_account:
        return None
    user = db.scalar(select(User).where(User.email == settings.demo_account))
    if user is None or user.disabled:
        return None
    held = list(db.execute(select(Membership.workspace_id, Membership.role).where(Membership.user_id == user.id)))
    if not held or any(role == Role.OWNER.value for _, role in held):
        return None
    if any(cost.ceiling_of(db, workspace_id) is None for workspace_id, _ in held):
        return None
    return user


def sign_in(db: Db, settings: Settings, address: str, user_agent: str, at: datetime) -> identity.SignedIn:
    """Start a session as the demo account. Commits. Raises "not found" with no demo, and a refusal when the
    demo cannot be used or this caller has started too many sessions of it."""
    if not settings.demo_account:
        raise not_found()
    user = ready(db, settings)
    if user is None:
        raise unavailable()
    if not identity.one_at_a_time(db, f"demo {identity.counted_as(address)}"):
        db.rollback()
        raise identity.too_many()
    started = db.scalar(
        select(func.count())
        .select_from(Session)
        .where(
            Session.user_id == user.id,
            Session.address == address,
            Session.created_at > at - settings.attempts_window,
        )
    )
    everywhere = db.scalar(
        select(func.count())
        .select_from(Session)
        .where(Session.user_id == user.id, Session.created_at > at - settings.attempts_window)
    )
    if (started or 0) >= settings.attempts_per_address or (everywhere or 0) >= DEMO_SESSIONS_PER_WINDOW:
        db.rollback()
        raise identity.too_many()
    done = identity.start_session(db, settings, user, address, user_agent, at)
    db.commit()
    return done


def make(
    db: Db, settings: Settings, *, owner_email: str, limit: str, demo_db: bool, at: datetime
) -> tuple[User, Workspace]:
    """Make the demo account, a workspace "Demo" owned by `owner_email` with the account as its editor, and
    the workspace's ceiling and limit; with `demo_db`, add the connection to the demo database. Does not
    commit. Raises `PeopleError` when it cannot."""
    if not settings.demo_account:
        raise people.PeopleError("GTF_DEMO_ACCOUNT is not set: it names the demo account")
    owner = db.scalar(select(User).where(User.email == identity.normalise_email(owner_email)))
    if owner is None:
        raise people.PeopleError(f"No account for {identity.normalise_email(owner_email)}: make it first")
    if owner.email == settings.demo_account:
        raise people.PeopleError("The demo account cannot own its workspace")
    # A password nobody is told: the account is signed in to only by "Try the demo".
    user = people.create_user(
        db,
        email=settings.demo_account,
        name="Demo",
        password=secrets.new_token(),
        min_length=settings.password_min_length,
        at=at,
    )
    workspace = people.create_workspace(db, name="Demo", owner_email=owner.email, at=at)
    people.set_member(db, workspace_id=workspace.id, email=user.email, role=Role.EDITOR, at=at)
    set_ceiling(db, settings, workspace.id, limit, at=at)
    if demo_db:
        connections.create(db, settings, workspace_id=workspace.id, actor=owner, at=at, **DEMO_DB)
    return user, workspace


def set_ceiling(db: Db, settings: Settings, workspace_id: uuid.UUID, ceiling: str | None, *, at: datetime) -> None:
    """Set a workspace's ceiling, or remove it with None, for the admin command and for a sign-up. Does not
    commit. Raises `PeopleError` for an amount that cannot be taken."""
    before = cost.ceiling_of(db, workspace_id)
    try:
        now = cost.set_ceiling(db, workspace_id, ceiling, at)
    except cost.CostError as e:
        raise people.PeopleError(str(e).rstrip(".")) from e
    if now != before:
        audit.record(
            db,
            at=at,
            actor=None,
            action="workspace.cost_ceiling_changed",
            workspace_id=workspace_id,
            target="monthly limit",
            details={
                "ceiling": cost.said(now) if now is not None else None,
                "was": cost.said(before) if before is not None else None,
                "limit": cost.said(lim) if (lim := cost.limit_of(db, workspace_id)) is not None else None,
                "currency": settings.currency,
            },
        )
