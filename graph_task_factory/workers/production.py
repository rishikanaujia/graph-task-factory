"""What makes a worker's or the reader's configuration unsafe in production (docs/product/R7.md).

A worker is the short-jobs worker, the builder or the runner: one program,
told apart by the queues it is started on. The builder and the runner keep
customer data in a folder; the short-jobs worker has none. No finding holds a
secret's value.
"""

from __future__ import annotations

from collections.abc import Sequence

from graph_task_factory.dal import accounts
from graph_task_factory.dal.db import URL_ENV, DatabaseNotConfigured, make_engine, make_session_factory
from graph_task_factory.utils import production, sealing
from graph_task_factory.utils.addresses import ALLOWED_HOSTS_ENV
from graph_task_factory.utils.email_links import EMAIL_LINKS_ENV
from graph_task_factory.utils.jobs import BUILD_QUEUE, QUEUE_URL_ENV, RUN_QUEUE, SHORT_QUEUE
from graph_task_factory.workers.settings import DATA_DIR_ENV, WorkerSettings

WORKER, READER = "The worker", "The reader"
# The queues whose jobs read or write the folder graphs and tasks are kept in.
DATA_QUEUES = frozenset({BUILD_QUEUE, RUN_QUEUE})


def queues_named(argv: Sequence[str]) -> set[str]:
    """The queues a worker's command line names (`--queues=a,b`, `--queues a,b`, `-Q a,b`). None named: empty."""
    named: set[str] = set()
    for at, word in enumerate(argv):
        if word.startswith("--queues="):
            listed = word.split("=", 1)[1]
        elif word in ("--queues", "-Q") and at + 1 < len(argv):
            listed = argv[at + 1]
        elif word.startswith("-Q") and len(word) > 2:
            listed = word[2:]
        else:
            continue
        named |= {queue.strip() for queue in listed.split(",") if queue.strip()}
    return named


# Where the runner reaches a gateway to models. Read here by name only: the runner's own settings read it.
GATEWAY_ENV = "LITELLM_BASE_URL"


def worker_findings(settings: WorkerSettings, queues: set[str] | None = None, gateway: str = "") -> list[str]:
    """Everything unsafe in a worker's settings. `queues` are those it is started on, when known: a worker on
    a queue that needs the data folder must have one. `gateway` is the runner's address for models, if it
    has one: the gateway's key and what is sent to models travel to it."""
    found = []
    if not settings.database_url:
        found.append(f"{URL_ENV} is not set.")
    else:
        found += production.secret_finding(
            f"The platform database's password, in {URL_ENV}", production.password_in(settings.database_url)
        )
    if not settings.queue_url:
        found.append(f"{QUEUE_URL_ENV} is not set: no job could reach this worker.")
    else:
        found += production.secret_finding(
            f"The queue's password, in {QUEUE_URL_ENV}", production.password_in(settings.queue_url)
        )
        found += production.plain_address_finding(
            settings.queue_url, QUEUE_URL_ENV, "the queue's password and every job", "redis"
        )
    found += _key_findings(settings)
    found += production.allowed_hosts_findings(settings.allowed_hosts, ALLOWED_HOSTS_ENV)
    if gateway and queues and RUN_QUEUE in queues:
        found += production.plain_address_finding(
            gateway, GATEWAY_ENV, "the gateway's key, and the names and values sent to models,"
        )
    found += mail_findings(settings, queues)
    needs_folder = bool(queues and queues & DATA_QUEUES)
    if settings.data_dir is not None or needs_folder:
        found += production.folder_findings(settings.data_dir, DATA_DIR_ENV, writes=True)
    return found


def mail_findings(settings: WorkerSettings, queues: set[str] | None) -> list[str]:
    """With links sent by email turned on, the short-jobs worker must be able to send them, and a link must
    lead to an address served over TLS (docs/product/R16.md). Names settings, never a value."""
    mail = settings.mail
    if not mail.on or not queues or SHORT_QUEUE not in queues:
        return []
    found = [
        f"{name} is not set: with {EMAIL_LINKS_ENV}=on this worker sends the links, and could not."
        for name in mail.missing()
    ]
    if mail.password:
        found += production.secret_finding("The mail server's password, in GTF_SMTP_PASSWORD", mail.password)
    if not mail.public_origin.startswith("https://"):
        found.append("GTF_PUBLIC_ORIGIN is not https: every link sent by email would carry its token in the clear.")
    return found


def account_findings(settings: WorkerSettings) -> list[str]:
    """Whether the account this worker connects to the platform database as is one production refuses: a
    superuser, or the tables' owner. Asked of the database itself, so it fails closed when it cannot be."""
    if not settings.database_url:
        return []
    try:
        engine = make_engine(settings.database_url)
    except DatabaseNotConfigured:
        return []
    try:
        return accounts.findings(make_session_factory(engine))
    finally:
        engine.dispose()


def _key_findings(settings: WorkerSettings) -> list[str]:
    if not settings.secrets_private_key:
        return [f"{sealing.PRIVATE_KEY_ENV} is not set: no stored password could be opened."]
    try:
        public = sealing.public_key_of(settings.secrets_private_key)
    except sealing.SecretError:
        return [f"{sealing.PRIVATE_KEY_ENV} is not a key made by `gtf-admin new-secret-key`."]
    if settings.secrets_public_key and settings.secrets_public_key != public:
        return [
            f"{sealing.PRIVATE_KEY_ENV} is not the pair of {sealing.PUBLIC_KEY_ENV}: what the API seals, "
            "this worker could not open."
        ]
    return []


def reader_findings(data_dir, token: str) -> list[str]:  # noqa: ANN001  (a Path; the reader's settings are its own)
    """Everything unsafe in the reader's settings: the token it must be shown, and the folder it reads."""
    found = production.secret_finding("GTF_READER_TOKEN, which the reader must be shown,", token)
    return found + production.folder_findings(data_dir, DATA_DIR_ENV, writes=False)
