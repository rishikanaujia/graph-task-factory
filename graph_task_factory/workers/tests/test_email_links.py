"""Deciding and sending what a request for a link calls for (docs/product/R16.md). No mail server is reached:
a sender that keeps what it is given stands in for one."""

from __future__ import annotations

import re
import smtplib
from dataclasses import replace
from datetime import timedelta
from email.message import EmailMessage

import pytest
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal.models import EmailLink, User
from graph_task_factory.utils import secrets
from graph_task_factory.utils.jobs import SHORT_QUEUE
from graph_task_factory.workers.email_links import send_link
from graph_task_factory.workers.mail import MailError, MailSettings
from graph_task_factory.workers.production import mail_findings
from graph_task_factory.workers.settings import WorkerSettings
from graph_task_factory.workers.tests.conftest import NOW

MARKER = "MARKER-the-mail-servers-own-password"
MAIL = MailSettings(
    on=True,
    host="smtp.example.com",
    user="no-reply@example.com",
    password=MARKER,
    sender="no-reply@example.com",
    public_origin="https://tasks.example.com",
    demo_account="demo@example.com",
)


class Kept:
    """Keeps each message instead of sending it, or fails as a mail server might."""

    def __init__(self, fail: Exception | None = None) -> None:
        self.messages: list[EmailMessage] = []
        self.fail = fail

    def __call__(self, settings: MailSettings, message: EmailMessage) -> None:
        if self.fail is not None:
            raise self.fail
        self.messages.append(message)


def request(db: Session, kind: str, email: str, name: str = "", **values: object) -> EmailLink:
    link = EmailLink(
        kind=kind,
        email=email,
        name=name,
        address="203.0.113.7",
        expires_at=NOW + timedelta(days=3650),
        failure="",
        **({"created_at": NOW} | values),
    )
    db.add(link)
    db.commit()
    return link


def account(db: Session, email: str, disabled: bool = False) -> None:
    db.add(User(email=email, name="X", password_hash="x", created_at=NOW, disabled=disabled))
    db.commit()


def token_in(message: EmailMessage) -> str:
    found = re.search(r"https://tasks\.example\.com/email-link#(\S+)", message.get_content())
    assert found, message.get_content()
    return found.group(1)


def test_a_sign_up_for_a_new_address_is_sent_a_link_whose_hash_alone_is_kept(
    db: Session, session_factory: sessionmaker[Session]
) -> None:
    """The token is in the mail and its hash in the database; the mail holds nothing the person wrote."""
    link = request(db, "sign_up", "nia@example.com", name="Visit http://bad.example now")
    kept = Kept()
    assert send_link(session_factory, link.id, MAIL, kept) == "link"
    (message,) = kept.messages
    db.refresh(link)
    token = token_in(message)
    assert link.token_hash == secrets.token_hash(token) and link.sent_at is not None and link.outcome == "link"
    assert (message["To"], message["From"]) == ("nia@example.com", "no-reply@example.com")
    assert "bad.example" not in message.as_string() and MARKER not in message.as_string()


def test_a_sign_up_for_an_address_with_an_account_is_sent_a_note_and_no_link(
    db: Session, session_factory: sessionmaker[Session]
) -> None:
    """The person learns they have an account; nobody gets a token."""
    account(db, "ada@example.com")
    link = request(db, "sign_up", "ada@example.com", name="Ada")
    kept = Kept()
    assert send_link(session_factory, link.id, MAIL, kept) == "notice"
    db.refresh(link)
    assert link.token_hash is None and "#" not in kept.messages[0].get_content()
    assert "/forgot-password" in kept.messages[0].get_content()


@pytest.mark.parametrize(
    ("email", "why"),
    [
        ("nobody@example.com", "no account"),
        ("gone@example.com", "disabled"),
        ("demo@example.com", "the demo's"),
    ],
)
def test_a_reset_is_sent_only_for_an_account_that_can_sign_in(
    db: Session, session_factory: sessionmaker[Session], email: str, why: str
) -> None:
    """No account, a disabled one or the demo's: nothing is sent, and why is recorded."""
    if why != "no account":
        account(db, email, disabled=why == "disabled")
    link = request(db, "reset", email)
    kept = Kept()
    assert send_link(session_factory, link.id, MAIL, kept) == "nothing"
    db.refresh(link)
    assert kept.messages == [] and link.failure == "no account that can sign in" and link.token_hash is None


def test_a_reset_for_an_account_is_sent_a_link_and_replaces_earlier_ones(
    db: Session, session_factory: sessionmaker[Session]
) -> None:
    """A later link for the same address and purpose takes the place of every earlier one."""
    account(db, "ada@example.com")
    first = request(db, "reset", "ada@example.com")
    second = request(db, "reset", "ada@example.com", created_at=NOW + timedelta(seconds=1))
    kept = Kept()
    send_link(session_factory, first.id, MAIL, kept)
    send_link(session_factory, second.id, MAIL, kept)
    db.refresh(first)
    db.refresh(second)
    assert first.replaced_at is not None and second.replaced_at is None
    assert "choose a new password" in kept.messages[1].get_content()


def test_a_link_sent_late_does_not_replace_a_later_one(db: Session, session_factory: sessionmaker[Session]) -> None:
    """Taken up out of order: the later request's link stands, and the earlier one, once replaced, is not sent."""
    account(db, "ada@example.com")
    first = request(db, "reset", "ada@example.com")
    second = request(db, "reset", "ada@example.com", created_at=NOW + timedelta(seconds=1))
    kept = Kept()
    assert send_link(session_factory, second.id, MAIL, kept) == "link"
    assert send_link(session_factory, first.id, MAIL, kept) == "nothing"
    db.refresh(first)
    db.refresh(second)
    assert (first.failure, second.replaced_at, len(kept.messages)) == ("a later one was sent first", None, 1)


def test_a_request_is_decided_once(db: Session, session_factory: sessionmaker[Session]) -> None:
    """A second delivery of the same job sends nothing."""
    link = request(db, "sign_up", "nia@example.com", name="Nia")
    kept = Kept()
    assert send_link(session_factory, link.id, MAIL, kept) == "link"
    assert send_link(session_factory, link.id, MAIL, kept) is None
    assert len(kept.messages) == 1


def test_a_mail_that_cannot_be_sent_is_recorded_by_its_kind_and_its_link_cannot_be_used(
    db: Session, session_factory: sessionmaker[Session], caplog: pytest.LogCaptureFixture
) -> None:
    """The server's words are kept nowhere, nor the password; the link was never sent, so it is of no use."""
    link = request(db, "sign_up", "nia@example.com", name="Nia")
    fail = Kept(smtplib.SMTPAuthenticationError(535, f"bad credentials for {MARKER} nia@example.com".encode()))
    send_link(session_factory, link.id, MAIL, fail)
    db.refresh(link)
    assert (link.failure, link.sent_at) == ("SMTPAuthenticationError", None) and link.failed_at is not None
    assert MARKER not in caplog.text and "nia@example.com" not in caplog.text


def test_no_more_than_three_mails_an_hour_go_to_one_address(
    db: Session, session_factory: sessionmaker[Session]
) -> None:
    """The fourth is recorded and not sent."""
    kept = Kept()
    outcomes = [
        send_link(session_factory, request(db, "sign_up", "nia@example.com", name="Nia").id, MAIL, kept)
        for _ in range(4)
    ]
    assert outcomes == ["link", "link", "link", "nothing"] and len(kept.messages) == 3


@pytest.mark.parametrize(
    ("mail", "why"),
    [
        (replace(MAIL, on=False), "links are off"),
        (replace(MAIL, host=""), "mail is not set up"),
    ],
)
def test_with_links_off_or_mail_not_set_up_nothing_is_sent(
    db: Session, session_factory: sessionmaker[Session], mail: MailSettings, why: str
) -> None:
    """Recorded as not sent, with why."""
    link = request(db, "sign_up", "nia@example.com", name="Nia")
    assert send_link(session_factory, link.id, mail, Kept()) == "nothing"
    db.refresh(link)
    assert link.failure == why


def test_a_request_past_its_time_is_not_sent(db: Session, session_factory: sessionmaker[Session]) -> None:
    """One taken up after its link would have ended is not sent."""
    link = request(db, "sign_up", "nia@example.com", name="Nia")
    link.expires_at = NOW
    db.commit()
    assert send_link(session_factory, link.id, MAIL, Kept()) == "nothing"


def test_the_mail_settings_are_read_and_have_no_plain_setting() -> None:
    """Defaults are off, TLS and port 465; starttls is 587; anything but tls or starttls is refused, and the
    password is not in the settings' text."""
    assert MailSettings.from_env({}) == MailSettings()
    read = MailSettings.from_env(
        {"GTF_EMAIL_LINKS": "on", "GTF_SMTP_SECURITY": "starttls", "GTF_SMTP_PASSWORD": MARKER}
    )
    assert (read.on, read.port, read.security) == (True, 587, "starttls") and MARKER not in repr(read)
    for bad in ({"GTF_SMTP_SECURITY": "plain"}, {"GTF_EMAIL_LINKS": "yes"}, {"GTF_SMTP_PORT": "x"}):
        with pytest.raises(MailError):
            MailSettings.from_env(bad)


def test_production_names_what_is_missing_for_mail_and_never_the_password() -> None:
    """With links on, the short-jobs worker needs every mail setting and an https origin; the builder does not
    send mail and is not asked. No finding holds the password."""
    settings = WorkerSettings(database_url="", mail=replace(MAIL, host="", public_origin="http://tasks.example.com"))
    found = mail_findings(settings, {SHORT_QUEUE})
    assert any("GTF_SMTP_HOST is not set" in f for f in found)
    assert any("GTF_PUBLIC_ORIGIN is not https" in f for f in found)
    assert not any(MARKER in f for f in found)
    assert mail_findings(settings, {"builds"}) == []
    weak = WorkerSettings(database_url="", mail=replace(MAIL, password="short"))
    assert any("GTF_SMTP_PASSWORD" in f for f in mail_findings(weak, {SHORT_QUEUE}))
    assert mail_findings(WorkerSettings(database_url="", mail=MAIL), {SHORT_QUEUE}) == []
