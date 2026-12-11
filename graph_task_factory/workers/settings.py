"""The worker's settings, all from the environment and all documented in `.env.example`."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from graph_task_factory.dal.builds import BuildPatience
from graph_task_factory.dal.connection_tests import Patience
from graph_task_factory.dal.data_checks import CheckPatience
from graph_task_factory.dal.db import URL_ENV
from graph_task_factory.dal.runs import RunPatience
from graph_task_factory.dal.task_edits import EditPatience
from graph_task_factory.utils.addresses import ALLOWED_HOSTS_ENV, AllowedHosts
from graph_task_factory.utils.jobs import QUEUE_URL_ENV
from graph_task_factory.utils.money import CURRENCY_ENV, DEFAULT_CURRENCY, currency_label
from graph_task_factory.utils.production import DEVELOPMENT, environment_of
from graph_task_factory.utils.sealing import PRIVATE_KEY_ENV, PUBLIC_KEY_ENV
from graph_task_factory.workers.mail import MailError, MailSettings

DATA_DIR_ENV = "GTF_DATA_DIR"


class SettingsError(Exception):
    """A setting cannot be used."""


@dataclass(frozen=True)
class WorkerSettings:
    # Holds the platform database's password, so it is kept out of the settings' text.
    database_url: str = field(repr=False)
    # Opens sealed secrets. Only the worker is given it. repr=False keeps it out of anything that prints settings.
    secrets_private_key: str = field(default="", repr=False)
    allowed_hosts: AllowedHosts = AllowedHosts()
    patience: Patience = Patience()
    # Where jobs arrive from. It holds the queue's password, so it too stays out of the settings' text.
    queue_url: str = field(default="", repr=False)
    # Where graph stores are kept: customer data. None for a worker that builds nothing.
    data_dir: Path | None = None
    build_patience: BuildPatience = BuildPatience()
    run_patience: RunPatience = RunPatience()
    edit_patience: EditPatience = EditPatience()
    check_patience: CheckPatience = CheckPatience()
    # The label on amounts of money, in the sentence that says a limit was reached.
    currency: str = DEFAULT_CURRENCY
    # development or production. In production a worker refuses to start on an unsafe configuration.
    environment: str = DEVELOPMENT
    # What the API seals with. Not needed to open anything: in production it is checked to be this key's pair.
    secrets_public_key: str = ""
    # Sending links by email (docs/product/R16.md). Only the short-jobs worker is given the mail server's
    # password; on any other worker these settings are off or empty.
    mail: MailSettings = MailSettings()

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> WorkerSettings:
        try:
            return cls(
                database_url=env.get(URL_ENV, ""),
                secrets_private_key=env.get(PRIVATE_KEY_ENV, ""),
                allowed_hosts=AllowedHosts.parse(env.get(ALLOWED_HOSTS_ENV, "")),
                patience=Patience.from_env(env),
                queue_url=env.get(QUEUE_URL_ENV, "").strip(),
                data_dir=Path(env[DATA_DIR_ENV]) if env.get(DATA_DIR_ENV, "").strip() else None,
                build_patience=BuildPatience.from_env(env),
                run_patience=RunPatience.from_env(env),
                edit_patience=EditPatience.from_env(env),
                check_patience=CheckPatience.from_env(env),
                currency=currency_label(env.get(CURRENCY_ENV, "")),
                environment=environment_of(env),
                secrets_public_key=env.get(PUBLIC_KEY_ENV, "").strip(),
                mail=MailSettings.from_env(env),
            )
        except (ValueError, MailError) as e:
            raise SettingsError(str(e)) from e
