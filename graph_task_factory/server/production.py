"""What makes the API's configuration unsafe in production (docs/product/R7.md).

Two kinds of finding: of the settings alone (`findings`), and of the platform
database (`database_findings`), which has to be asked. `refuse` raises with
both when the environment is production; in development nothing is checked.
No finding holds a secret's value.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import accounts, migrations
from graph_task_factory.dal.db import URL_ENV
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils import production, sealing
from graph_task_factory.utils.addresses import ALLOWED_HOSTS_ENV
from graph_task_factory.utils.jobs import QUEUE_URL_ENV

SERVICE = "The API"
# The most proxies an installation is behind: the one the guide puts in front, and perhaps one more.
MAX_HOPS = 3
# People's passwords. A guess at the least that is not a word or two.
MIN_PASSWORD_LENGTH = 12


def findings(settings: Settings) -> list[str]:
    """Everything unsafe in the API's settings, each as a sentence naming the setting."""
    found = []
    if urlsplit(settings.public_origin).scheme != "https":
        found.append(
            "GTF_PUBLIC_ORIGIN is not https. In production people reach the application over TLS, "
            "and its cookies are sent only over TLS."
        )
    if not settings.database_url:
        found.append(f"{URL_ENV} is not set.")
    else:
        found += production.secret_finding(
            f"The platform database's password, in {URL_ENV}", production.password_in(settings.database_url)
        )
    if not settings.queue_url:
        found.append(f"{QUEUE_URL_ENV} is not set: no connection could be tested, no graph built and no task made.")
    else:
        found += production.secret_finding(
            f"The queue's password, in {QUEUE_URL_ENV}", production.password_in(settings.queue_url)
        )
    found += production.secret_finding("GTF_READER_TOKEN, which the API shows the reader,", settings.reader_token)
    if not settings.secrets_public_key:
        found.append(
            f"{sealing.PUBLIC_KEY_ENV} is not set: no connection's password could be stored. "
            "Make the pair with `gtf-admin new-secret-key`."
        )
    found += production.allowed_hosts_findings(settings.allowed_hosts, ALLOWED_HOSTS_ENV)
    if settings.forwarded_hops > MAX_HOPS:
        found.append(
            f"GTF_FORWARDED_HOPS is {settings.forwarded_hops}. Set it to the number of proxies in front, which "
            f"is one or two: past that a caller can choose the address their failed sign-ins are counted against."
        )
    if settings.password_min_length < MIN_PASSWORD_LENGTH:
        found.append(
            f"GTF_PASSWORD_MIN_LENGTH is {settings.password_min_length}; "
            f"in production it is at least {MIN_PASSWORD_LENGTH}."
        )
    found += production.plain_address_finding(
        settings.queue_url, QUEUE_URL_ENV, "the queue's password and every job", "redis"
    )
    if settings.forwarded_hops < 1:
        found.append(
            "GTF_FORWARDED_HOPS is 0, which says nothing is in front of the API. In an installation the web "
            "application is: at 0, every failed sign-in would be counted against it and not the caller."
        )
    return found


def database_findings(session_factory: sessionmaker[Session]) -> list[str]:
    """Whether the platform database's tables are at the migration this code needs. Fails closed: a database
    that cannot be asked is a finding."""
    needed = migrations.needed()
    if needed is None:
        return ["The migrations are not beside the code, so it cannot be told which the platform database needs."]
    try:
        with session_factory() as db:
            at = migrations.current(db)
    except SQLAlchemyError as e:
        # The driver's text can repeat the database's address, which holds its password.
        return [f"The platform database could not be asked which migration it is at ({type(e).__name__})."]
    if at == needed:
        return []
    where = f"at migration {at}" if at else "not migrated"
    return [f"The platform database is {where}; this version needs {needed}. Run `alembic upgrade head`."]


def refuse(settings: Settings, session_factory: sessionmaker[Session]) -> None:
    """Raise `UnsafeConfiguration` when the API is in production on an unsafe configuration."""
    if settings.environment != production.PRODUCTION:
        return
    found = findings(settings) + database_findings(session_factory) + accounts.findings(session_factory)
    production.refuse_if_unsafe(SERVICE, settings.environment, found)
