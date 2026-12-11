"""Signing in, sessions and signing out (ACC-1, ACC-5).

- A failed sign-in answers the same whatever was wrong, and takes as long for
  an unknown address as for a known one.
- Failures are counted in the database. Past the limit, further attempts are
  refused without the password being looked at. If the count cannot be read,
  sign-in is refused (fail closed).
- A session is a random token; only its hash is stored. It ends at a fixed
  age, or when unused for too long, or when its person is disabled.
"""

from __future__ import annotations

import ipaddress
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import Session, SignInAttempt, User
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils import secrets

COOKIE = "gtf_session"
# A session's last-used time is written at most this often, so that reading a page does not write a row.
TOUCH_EVERY = timedelta(minutes=1)
# Longest password looked at. Hashing is slow on purpose; this stops a huge one being used to keep the server busy.
MAX_PASSWORD = 1024


def _failed() -> ApiError:
    # One sentence whatever was wrong: no account, a wrong password, or a disabled person.
    return ApiError(401, "sign_in_failed", "That email address and password do not match an account.")


def _too_many() -> ApiError:
    return ApiError(429, "too_many_attempts", "Too many failed attempts. Wait a few minutes and try again.")


def _unavailable() -> ApiError:
    return ApiError(503, "sign_in_unavailable", "Sign-in is not available at the moment. Try again shortly.")


def now() -> datetime:
    return datetime.now(UTC)


def normalise_email(email: str) -> str:
    return email.strip().lower()


@dataclass(frozen=True)
class SignedIn:
    user: User
    # The token for the browser. It exists only here and in the cookie.
    token: str
    expires_at: datetime


@dataclass(frozen=True)
class Failures:
    """Failed attempts in the window, as the three limits count them."""

    # For this email address from this caller's address, since that email last signed in.
    by_this_caller: int
    # For this email address from anywhere, since it last signed in.
    for_email: int
    # From this caller's address, for any email address.
    from_address: int


def recent_failures(db: Db, email: str, address: str, since: datetime) -> Failures:
    """Failed attempts since `since`, as the limits count them.

    The limit that a few mistakes reach is for an email address **from one
    caller's address**: counted for the email alone, anyone who knew a
    person's address could keep them from signing in with five wrong
    passwords every quarter of an hour. Guessing from many addresses is held
    by a far higher limit for the email from anywhere.
    """
    last_success = db.scalar(
        select(func.max(SignInAttempt.at)).where(
            SignInAttempt.email == email, SignInAttempt.succeeded.is_(True), SignInAttempt.at > since
        )
    )
    failed_for_email = (
        select(func.count())
        .select_from(SignInAttempt)
        .where(
            SignInAttempt.email == email,
            SignInAttempt.succeeded.is_(False),
            SignInAttempt.at > (last_success or since),
        )
    )
    from_address = db.scalar(
        select(func.count())
        .select_from(SignInAttempt)
        .where(SignInAttempt.address == address, SignInAttempt.succeeded.is_(False), SignInAttempt.at > since)
    )
    return Failures(
        by_this_caller=int(db.scalar(failed_for_email.where(SignInAttempt.address == address)) or 0),
        for_email=int(db.scalar(failed_for_email) or 0),
        from_address=int(from_address or 0),
    )


def one_at_a_time(db: Db, *what: str) -> bool:
    """Whether this attempt may go on now: no other attempt that shares any of these (an email address, a
    caller's address) is being checked. Holds them until this transaction ends.

    The limits are a count read before a password is checked and an attempt
    written after. Without this, requests sent together all read the count
    before any has written, and all are let through: as many guesses at once
    as the API will take, where the limit says five.

    It does not wait. One that waited held a connection to the platform
    database while it did, and requests sent together could hold every one of
    them; one that finds another attempt under way is refused at once.
    """
    return all(
        db.execute(select(func.pg_try_advisory_xact_lock(func.hashtext(f"gtf attempt {name}")))).scalar_one()
        for name in what
    )


# How many passwords are checked at once in this process. Each check takes about 64 MiB and 25 ms; four is
# about 256 MiB, and 160 checks a second. A guess, held to what a small machine has to spare.
CHECKS_AT_ONCE = 4
# How long an attempt waits for its turn to have its password checked, before it is told to try again.
WAIT_FOR_A_CHECK_SECONDS = 2.0
_checking = threading.BoundedSemaphore(CHECKS_AT_ONCE)


def counted_as(address: str) -> str:
    """The address failed attempts are counted against. An IPv6 caller is given a /64 network, not one
    address: with one, they have more addresses than any limit counts."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is not None:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False))
    return str(parsed)


def _busy() -> ApiError:
    return ApiError(429, "too_many_attempts", "Another attempt is being checked. Try again in a moment.")


def sign_in(
    db: Db, settings: Settings, email: str, password: str, address: str, user_agent: str, at: datetime | None = None
) -> SignedIn:
    """Check a password and start a session. Commits. Raises `ApiError` when it does not sign the person in."""
    at = at or now()
    email = normalise_email(email)
    counted = counted_as(address)
    # A turn to have a password checked is waited for before anything is asked of the database, so that
    # waiting holds none of its connections.
    if not _checking.acquire(timeout=WAIT_FOR_A_CHECK_SECONDS):
        raise _busy()
    try:
        try:
            if not one_at_a_time(db, f"email {email}", f"address {counted}"):
                db.rollback()
                raise _busy()
            failed = recent_failures(db, email, counted, at - settings.attempts_window)
        except SQLAlchemyError as e:
            db.rollback()
            raise _unavailable() from e
        if (
            failed.by_this_caller >= settings.attempts_per_email
            or failed.from_address >= settings.attempts_per_address
            or failed.for_email >= settings.attempts_per_email_anywhere
        ):
            db.rollback()
            raise _too_many()

        user = db.scalar(select(User).where(User.email == email))
        # The hash is checked whether or not there is an account, so the time taken says nothing.
        right = len(password) <= MAX_PASSWORD and secrets.verify_password(
            user.password_hash if user else None, password
        )
    finally:
        _checking.release()
    matches = right and user is not None and not user.disabled
    db.add(SignInAttempt(email=email, address=counted, at=at, succeeded=matches))
    if not matches or user is None:
        db.commit()
        raise _failed()

    if secrets.needs_rehash(user.password_hash):
        user.password_hash = secrets.hash_password(password)
    done = start_session(db, settings, user, address, user_agent, at)
    db.commit()
    return done


def start_session(db: Db, settings: Settings, user: User, address: str, user_agent: str, at: datetime) -> SignedIn:
    """Add a session for a person who has just proved who they are. Does not commit."""
    token = secrets.new_token()
    expires = at + settings.session_lifetime
    db.add(
        Session(
            user_id=user.id,
            token_hash=secrets.token_hash(token),
            created_at=at,
            last_used_at=at,
            expires_at=expires,
            address=address,
            user_agent=user_agent[:300],
        )
    )
    return SignedIn(user=user, token=token, expires_at=expires)


def too_many() -> ApiError:
    """What is answered once failed attempts are past the limit, for sign-in and for anything counted with it."""
    return _too_many()


def session_user(db: Db, settings: Settings, token: str | None, at: datetime | None = None) -> User | None:
    """The person a session token belongs to, or None when it does not name a session that is still good."""
    if not token:
        return None
    at = at or now()
    row = db.execute(
        select(Session, User)
        .join(User, User.id == Session.user_id)
        .where(Session.token_hash == secrets.token_hash(token))
    ).first()
    if row is None:
        return None
    session, user = row
    if user.disabled or session.expires_at <= at or session.last_used_at + settings.session_idle <= at:
        return None
    if at - session.last_used_at >= TOUCH_EVERY:
        session.last_used_at = at
        db.commit()
    return user


def sign_out(db: Db, token: str | None) -> None:
    """End the session a token names, if there is one. Commits."""
    if token:
        db.execute(delete(Session).where(Session.token_hash == secrets.token_hash(token)))
        db.commit()
