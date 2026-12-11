"""The API's settings, all from the environment and all documented in `.env.example`."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urlsplit

from graph_task_factory.dal.builds import BuildPatience
from graph_task_factory.dal.connection_tests import Patience
from graph_task_factory.dal.cost import CostError, amount
from graph_task_factory.dal.data_checks import CheckPatience
from graph_task_factory.dal.db import URL_ENV
from graph_task_factory.dal.runs import RunPatience
from graph_task_factory.dal.task_edits import EditPatience
from graph_task_factory.utils import sealing
from graph_task_factory.utils.addresses import ALLOWED_HOSTS_ENV, AllowedHosts
from graph_task_factory.utils.email_links import EMAIL_LINK_MINUTES_ENV, EMAIL_LINKS_ENV
from graph_task_factory.utils.jobs import QUEUE_URL_ENV
from graph_task_factory.utils.money import CURRENCY_ENV, currency_label
from graph_task_factory.utils.production import DEVELOPMENT, environment_of


class SettingsError(Exception):
    """A setting is missing or cannot be used."""


def _choice(env: Mapping[str, str], name: str, allowed: tuple[str, ...]) -> str:
    """One of `allowed`, the first when unset. Anything else is refused rather than taken for the first."""
    value = env.get(name, "").strip().lower() or allowed[0]
    if value not in allowed:
        raise SettingsError(f"{name} must be {' or '.join(allowed)}")
    return value


def _currency(text: str) -> str:
    try:
        return currency_label(text)
    except ValueError as e:
        raise SettingsError(str(e)) from e


def _int(env: Mapping[str, str], name: str, default: int, least: int = 1) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as e:
        raise SettingsError(f"{name} must be a whole number") from e
    if value < least:
        raise SettingsError(f"{name} must be at least {least}")
    return value


@dataclass(frozen=True)
class Settings:
    # Holds the platform database's password, so it is kept out of the settings' text.
    database_url: str = field(repr=False)
    # Where people open the application. A request that changes something must come from here.
    public_origin: str = "http://localhost:3000"
    # A session ends this long after it was made, or after this long unused. Both are guesses.
    session_days: int = 30
    session_idle_days: int = 7
    # Failed sign-ins allowed within the window before more are refused (ACC-5). Guesses.
    # For one email address from one caller's address: what a person's own mistakes reach.
    attempts_per_email: int = 5
    # From one caller's address, whatever the email.
    attempts_per_address: int = 20
    # For one email address from anywhere: what guessing from many addresses reaches. Far above the first,
    # so that someone who only knows a person's address cannot cheaply keep them from signing in.
    attempts_per_email_anywhere: int = 100
    attempts_window_minutes: int = 15
    password_min_length: int = 12
    # How long an invitation can be accepted. A guess: long enough to be sent on and read.
    invitation_days: int = 7
    # How many proxies this API is behind. 0: the caller's address is the one that connected.
    # 1: it is the last entry the proxy added to X-Forwarded-For. Wrong either way is unsafe:
    # too low and every person shares the proxy's address; too high and a caller can make one up.
    forwarded_hops: int = 0
    # Seals connection passwords. It cannot open them: the API is never given the private key.
    # Empty means secrets are not set up, and saving a connection is refused.
    secrets_public_key: str = ""
    # Private networks and hosts the installation has said its databases are on.
    allowed_hosts: AllowedHosts = AllowedHosts()
    # How long an unfinished connection test is believed.
    patience: Patience = Patience()
    # How long a running graph build is believed without a sign of life.
    build_patience: BuildPatience = BuildPatience()
    # Where background jobs are sent. It holds the queue's password, so it is kept out of the settings' text.
    queue_url: str = field(default="", repr=False)
    # Where the reader is, and what it must be shown. Without an address, no graph can be read.
    reader_url: str = ""
    reader_token: str = field(default="", repr=False)
    # How long a run is believed without a sign of life before it is shown as interrupted.
    run_patience: RunPatience = RunPatience()
    # How long the check of a person's edit is believed once the runner has taken it up.
    edit_patience: EditPatience = EditPatience()
    # How long a running check of tasks' data is believed without a sign of life.
    check_patience: CheckPatience = CheckPatience()
    # The most tasks one run may be asked for. A guess: with a local model a task takes about a
    # minute, so this is most of an hour.
    max_run_tasks: int = 50
    # The most connections one workspace may have. Every connection's builds, tests and runs share the
    # installation's workers with every other workspace's; without a bound, one workspace could fill
    # them for everyone. Decided on 10 December 2026.
    max_connections_per_workspace: int = 50
    # What amounts of money are in, as a label on every figure. Nothing is converted.
    currency: str = "USD"
    # The email address of the account "Try the demo" signs in as (docs/product/R15.md). Empty: no demo.
    demo_account: str = ""
    # Whether anyone may sign up (docs/product/R16.md). Needs email links.
    sign_up: bool = False
    # Whether links are sent by email: to sign up, and to reset a forgotten password.
    email_links: bool = False
    # The monthly limit, and its ceiling, of a workspace made by signing up, in `currency`. A guess at
    # what lets a person try a run or two and no more; whoever runs the installation can raise one.
    sign_up_limit: str = "1"
    # How long a link sent by email can be used. A guess: long enough for mail to arrive and be read.
    email_link_minutes: int = 60
    # development or production. In production the API refuses to start on an unsafe configuration
    # (`server/production.py`); in development nothing is checked.
    environment: str = DEVELOPMENT

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        origin = env.get("GTF_PUBLIC_ORIGIN", "").strip().rstrip("/") or cls.public_origin
        parts = urlsplit(origin)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path:
            raise SettingsError("GTF_PUBLIC_ORIGIN must be an origin such as https://tasks.example.com")
        public_key = env.get(sealing.PUBLIC_KEY_ENV, "").strip()
        try:
            environment = environment_of(env)
            if public_key:
                # Refused at start, not when the first person saves a connection.
                sealing.fingerprint(public_key)
            allowed_hosts = AllowedHosts.parse(env.get(ALLOWED_HOSTS_ENV, ""))
            patience = Patience.from_env(env)
            build_patience = BuildPatience.from_env(env)
            run_patience = RunPatience.from_env(env)
            edit_patience = EditPatience.from_env(env)
            check_patience = CheckPatience.from_env(env)
        except (sealing.SecretError, ValueError) as e:
            raise SettingsError(str(e)) from e
        sign_up = _choice(env, "GTF_SIGN_UP", ("closed", "open")) == "open"
        email_links = _choice(env, EMAIL_LINKS_ENV, ("off", "on")) == "on"
        if sign_up and not email_links:
            raise SettingsError(
                f"GTF_SIGN_UP=open needs {EMAIL_LINKS_ENV}=on: a sign-up is proved by a link sent by email"
            )
        sign_up_limit = env.get("GTF_SIGN_UP_LIMIT", "").strip() or cls.sign_up_limit
        try:
            amount(sign_up_limit, "GTF_SIGN_UP_LIMIT")
        except CostError as e:
            raise SettingsError(str(e)) from e
        demo_account = env.get("GTF_DEMO_ACCOUNT", "").strip().lower()
        if demo_account and ("@" not in demo_account or " " in demo_account):
            raise SettingsError("GTF_DEMO_ACCOUNT must be an email address")
        return cls(
            demo_account=demo_account,
            sign_up=sign_up,
            email_links=email_links,
            sign_up_limit=sign_up_limit,
            email_link_minutes=_int(env, EMAIL_LINK_MINUTES_ENV, cls.email_link_minutes),
            environment=environment,
            secrets_public_key=public_key,
            allowed_hosts=allowed_hosts,
            patience=patience,
            build_patience=build_patience,
            run_patience=run_patience,
            edit_patience=edit_patience,
            check_patience=check_patience,
            max_run_tasks=_int(env, "GTF_RUN_MAX_TASKS", cls.max_run_tasks),
            max_connections_per_workspace=_int(
                env, "GTF_MAX_CONNECTIONS_PER_WORKSPACE", cls.max_connections_per_workspace
            ),
            currency=_currency(env.get(CURRENCY_ENV, "")),
            queue_url=env.get(QUEUE_URL_ENV, "").strip(),
            reader_url=env.get("GTF_READER_URL", "").strip().rstrip("/"),
            reader_token=env.get("GTF_READER_TOKEN", "").strip(),
            database_url=env.get(URL_ENV, ""),
            public_origin=origin,
            session_days=_int(env, "GTF_SESSION_DAYS", cls.session_days),
            session_idle_days=_int(env, "GTF_SESSION_IDLE_DAYS", cls.session_idle_days),
            attempts_per_email=_int(env, "GTF_SIGN_IN_ATTEMPTS_PER_EMAIL", cls.attempts_per_email),
            attempts_per_address=_int(env, "GTF_SIGN_IN_ATTEMPTS_PER_ADDRESS", cls.attempts_per_address),
            attempts_per_email_anywhere=_int(
                env, "GTF_SIGN_IN_ATTEMPTS_PER_EMAIL_ANYWHERE", cls.attempts_per_email_anywhere
            ),
            attempts_window_minutes=_int(env, "GTF_SIGN_IN_WINDOW_MINUTES", cls.attempts_window_minutes),
            password_min_length=_int(env, "GTF_PASSWORD_MIN_LENGTH", cls.password_min_length, least=8),
            invitation_days=_int(env, "GTF_INVITATION_DAYS", cls.invitation_days),
            forwarded_hops=_int(env, "GTF_FORWARDED_HOPS", cls.forwarded_hops, least=0),
        )

    @property
    def session_lifetime(self) -> timedelta:
        return timedelta(days=self.session_days)

    @property
    def session_idle(self) -> timedelta:
        return timedelta(days=self.session_idle_days)

    @property
    def attempts_window(self) -> timedelta:
        return timedelta(minutes=self.attempts_window_minutes)

    @property
    def secure_cookies(self) -> bool:
        """Cookies are sent only over TLS, except to an application opened on this machine over plain HTTP.
        Opened on this machine over https, as production may be, they are sent only over TLS too."""
        parts = urlsplit(self.public_origin)
        return parts.scheme == "https" or parts.hostname not in ("localhost", "127.0.0.1", "::1")
