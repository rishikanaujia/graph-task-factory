"""Sending mail: the worker's mail settings, and one message sent over an encrypted connection.

Only the short-jobs worker is given the mail server's password
(`deploy/docker-compose.yml`); the API, the builder, the runner and the reader
never are. The password is never in a log line, an error or a finding: a
failure is told by its kind alone, since a mail server's reply can repeat what
it was sent (docs/product/R16.md).

Mail goes over TLS from the start (`tls`, port 465) or after STARTTLS
(`starttls`, port 587), with the server's certificate checked. There is no
plain setting.
"""

from __future__ import annotations

import smtplib
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.message import EmailMessage
from urllib.parse import urlsplit

from graph_task_factory.utils.email_links import EMAIL_LINK_MINUTES_ENV, EMAIL_LINKS_ENV

TLS, STARTTLS = "tls", "starttls"
# Seconds to connect to the mail server and for each reply. A guess: a mail server that has not answered in
# this long is not going to, and the worker's other jobs are waiting behind this one.
SMTP_TIMEOUT = 20

# What sends a message. Replaced in tests: no test reaches a real mail server.
Sender = Callable[["MailSettings", EmailMessage], None]


class MailError(Exception):
    """A mail setting cannot be used."""


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise MailError(f"{name} must be a whole number") from None
    if value < 1:
        raise MailError(f"{name} must be at least 1")
    return value


@dataclass(frozen=True)
class MailSettings:
    # Whether links are sent at all (GTF_EMAIL_LINKS). Off: every request is recorded as not sent.
    on: bool = False
    host: str = ""
    port: int = 465
    security: str = TLS
    user: str = ""
    # The mail server's password. repr=False keeps it out of anything that prints settings.
    password: str = field(default="", repr=False)
    # The address mail is sent from.
    sender: str = ""
    # Where people open the application: every link starts with it.
    public_origin: str = "http://localhost:3000"
    link_minutes: int = 60
    # The demo account (R15): a reset is never sent for it.
    demo_account: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> MailSettings:
        switch = env.get(EMAIL_LINKS_ENV, "").strip().lower() or "off"
        if switch not in ("off", "on"):
            raise MailError(f"{EMAIL_LINKS_ENV} must be off or on")
        security = env.get("GTF_SMTP_SECURITY", "").strip().lower() or TLS
        if security not in (TLS, STARTTLS):
            # No plain setting: a password and a link sent in the clear are a password and a link given away.
            raise MailError(f"GTF_SMTP_SECURITY must be {TLS} or {STARTTLS}")
        origin = env.get("GTF_PUBLIC_ORIGIN", "").strip().rstrip("/") or cls.public_origin
        parts = urlsplit(origin)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path:
            raise MailError("GTF_PUBLIC_ORIGIN must be an origin such as https://tasks.example.com")
        return cls(
            on=switch == "on",
            host=env.get("GTF_SMTP_HOST", "").strip(),
            port=_int(env, "GTF_SMTP_PORT", 465 if security == TLS else 587),
            security=security,
            user=env.get("GTF_SMTP_USER", "").strip(),
            password=env.get("GTF_SMTP_PASSWORD", ""),
            sender=env.get("GTF_MAIL_FROM", "").strip(),
            public_origin=origin,
            link_minutes=_int(env, EMAIL_LINK_MINUTES_ENV, cls.link_minutes),
            demo_account=env.get("GTF_DEMO_ACCOUNT", "").strip().lower(),
        )

    def missing(self) -> list[str]:
        """The settings that sending needs and that are not set. Names only."""
        wanted = {
            "GTF_SMTP_HOST": self.host,
            "GTF_SMTP_USER": self.user,
            "GTF_SMTP_PASSWORD": self.password,
            "GTF_MAIL_FROM": self.sender,
        }
        return [name for name, value in wanted.items() if not value]


def send_over_smtp(settings: MailSettings, message: EmailMessage) -> None:
    """Send one message, encrypted, with the server's certificate checked. Raises whatever the library raises;
    the caller keeps only its kind."""
    context = ssl.create_default_context()
    if settings.security == TLS:
        with smtplib.SMTP_SSL(settings.host, settings.port, timeout=SMTP_TIMEOUT, context=context) as server:
            server.login(settings.user, settings.password)
            server.send_message(message)
        return
    with smtplib.SMTP(settings.host, settings.port, timeout=SMTP_TIMEOUT) as server:
        server.starttls(context=context)
        server.login(settings.user, settings.password)
        server.send_message(message)
