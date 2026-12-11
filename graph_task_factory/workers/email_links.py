"""Deciding what to send for a request for a link, and sending it (docs/product/R16.md).

The API recorded the request without looking at whether the address has an
account; that is decided here, so that the API's answer says nothing:

- sign-up, no account: a link to choose a password;
- sign-up, an account: a note saying so, with no link;
- reset, an account that can sign in and is not the demo's: a link;
- anything else: nothing.

A request is decided once: it is claimed by a conditional write. A link's
token is made here, its hash written before the mail is sent, and the token
put in the mail and nowhere else. A link counts as sent only once the mail
server took it; one that could not be sent cannot be used.

Neither mail holds the name a person gave: a stranger could otherwise put
words of theirs in a mail to any address.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal.models import EmailLink, User
from graph_task_factory.utils import secrets
from graph_task_factory.utils.email_links import (
    LINK,
    LINK_PAGE,
    MAILS_PER_ADDRESS_PER_HOUR,
    NOTHING,
    NOTICE,
    RESET,
    SIGN_UP,
)
from graph_task_factory.workers.mail import MailSettings, Sender, send_over_smtp

log = logging.getLogger(__name__)

PRODUCT = "Graph Task Factory"


def _now() -> datetime:
    return datetime.now(UTC)


def _decide(db: Session, link: EmailLink, mail: MailSettings, at: datetime) -> tuple[str, str]:
    """What to send, and why nothing is sent when it is not."""
    if not mail.on:
        return NOTHING, "links are off"
    if mail.missing():
        return NOTHING, "mail is not set up"
    if link.expires_at <= at:
        return NOTHING, "ended before it was taken up"
    if link.replaced_at is not None:
        return NOTHING, "a later one was sent first"
    sent = db.scalar(
        select(func.count())
        .select_from(EmailLink)
        .where(EmailLink.email == link.email, EmailLink.sent_at > at - timedelta(hours=1))
    )
    if (sent or 0) >= MAILS_PER_ADDRESS_PER_HOUR:
        return NOTHING, "the limit for the address"
    user = db.scalar(select(User).where(User.email == link.email))
    if link.kind == SIGN_UP:
        return (NOTICE, "") if user is not None else (LINK, "")
    if link.kind == RESET and user is not None and not user.disabled and user.email != mail.demo_account:
        return LINK, ""
    return NOTHING, "no account that can sign in"


def message_for(link: EmailLink, outcome: str, token: str, mail: MailSettings) -> EmailMessage:
    """The mail itself. Plain text; it holds the link's token, and nothing the person who asked wrote."""
    message = EmailMessage()
    message["From"] = mail.sender
    message["To"] = link.email
    origin = mail.public_origin
    if outcome == NOTICE:
        message["Subject"] = f"You already have an account on {PRODUCT}"
        message.set_content(
            f"Someone asked to sign up to {PRODUCT} with this address, which already has an account.\n\n"
            f"To sign in: {origin}/sign-in\n"
            f"If you have forgotten your password: {origin}/forgot-password\n\n"
            "If it was not you, you can ignore this mail. Nothing has changed.\n"
        )
        return message
    action = "finish signing up" if link.kind == SIGN_UP else "choose a new password"
    message["Subject"] = (
        f"Finish signing up to {PRODUCT}" if link.kind == SIGN_UP else f"Choose a new password for {PRODUCT}"
    )
    message.set_content(
        f"To {action}, open this link:\n\n"
        f"{origin}{LINK_PAGE}#{token}\n\n"
        f"It can be used once, for {mail.link_minutes} minutes.\n\n"
        "If you did not ask for this, you can ignore this mail. Nothing changes until the link is used.\n"
    )
    return message


def send_link(
    sessions: sessionmaker[Session], link_id: uuid.UUID, mail: MailSettings, sender: Sender = send_over_smtp
) -> str | None:
    """Decide and send what a request for a link calls for. Returns what was decided, or None when the request
    was already taken up or does not exist."""
    at = _now()
    with sessions() as db:
        claimed = db.execute(
            update(EmailLink).where(EmailLink.id == link_id, EmailLink.claimed_at.is_(None)).values(claimed_at=at)
        )
        if claimed.rowcount != 1:
            db.rollback()
            return None
        link = db.get(EmailLink, link_id)
        if link is None:  # pragma: no cover - claimed just now
            return None
        outcome, why = _decide(db, link, mail, at)
        token = ""
        if outcome == LINK:
            token = secrets.new_token()
            # A later link for the same address and purpose takes the place of every earlier one, and of
            # none asked for after it: those are sent in their turn, and take this one's place.
            db.execute(
                update(EmailLink)
                .where(
                    EmailLink.email == link.email,
                    EmailLink.kind == link.kind,
                    EmailLink.id != link.id,
                    EmailLink.created_at <= link.created_at,
                    EmailLink.used_at.is_(None),
                    EmailLink.replaced_at.is_(None),
                )
                .values(replaced_at=at)
            )
            link.token_hash = secrets.token_hash(token)
        link.outcome = outcome
        if outcome == NOTHING:
            link.failure = why
        # The hash is kept before the mail goes: a link mailed and not recorded could never be used.
        db.commit()
        if outcome == NOTHING:
            log.info("email link %s: nothing sent (%s)", link_id, why)
            return outcome
        try:
            sender(mail, message_for(link, outcome, token, mail))
        except Exception as e:
            # Only the kind: a mail server's reply can repeat the address, and the message holds the token.
            link.failed_at, link.failure = _now(), type(e).__name__
            db.commit()
            log.warning("email link %s could not be sent: %s", link_id, type(e).__name__)
            return outcome
        link.sent_at = _now()
        db.commit()
        log.info("email link %s: sent a %s", link_id, outcome)
        return outcome
