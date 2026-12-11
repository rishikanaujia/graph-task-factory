"""The workers and the reader in production: what each refuses to start on, and the command that says so."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from graph_task_factory.utils import sealing
from graph_task_factory.utils.production import UnsafeConfiguration
from graph_task_factory.workers import check, production
from graph_task_factory.workers import reader as reader_service
from graph_task_factory.workers.reader import ReaderSettings
from graph_task_factory.workers.settings import SettingsError, WorkerSettings
from graph_task_factory.workers.tests.conftest import KEYS

DB_SECRET, QUEUE_SECRET, TOKEN = "MARKER-db-4f9a2c7e1b", "MARKER-queue-8d3e5a1f", "MARKER-token-2b7c9e4d6a"
SAFE = WorkerSettings(
    environment="production",
    database_url=f"postgresql+psycopg://gtf:{DB_SECRET}@db:5432/gtf",
    queue_url=f"redis://:{QUEUE_SECRET}@redis:6379/0",
    secrets_private_key=KEYS[1],
    secrets_public_key=KEYS[0],
)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    made = tmp_path / "data"
    made.mkdir(mode=0o700)
    return made


@pytest.fixture(autouse=True)
def account_is_the_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are of the settings. Which account a service connects as is asked of a real database, and
    is tested in `dal/tests/test_accounts.py`; here it is the services' own."""
    from graph_task_factory.dal import accounts

    monkeypatch.setattr(accounts, "findings", lambda _sessions: [])


def test_a_safe_worker_has_no_finding_and_a_builder_needs_a_closed_folder(folder: Path) -> None:
    """The short-jobs worker keeps no data and needs no folder. On the builds or runs queue a folder is needed;
    given one, it must be closed to everyone else."""
    assert production.worker_findings(SAFE, {"celery"}) == []
    assert production.worker_findings(SAFE, None) == []
    (missing,) = production.worker_findings(SAFE, {"builds"})
    assert missing == "GTF_DATA_DIR is not set: there is nowhere to keep graphs and tasks."
    assert production.worker_findings(SAFE, {"runs"}) == [missing]
    with_folder = dataclasses.replace(SAFE, data_dir=folder)
    assert production.worker_findings(with_folder, {"builds"}) == []
    folder.chmod(0o755)
    (opened,) = production.worker_findings(with_folder, {"celery"})
    assert "accounts other than its owner can open" in opened


@pytest.mark.parametrize(
    ("changed", "says"),
    [
        ({"database_url": ""}, "GTF_DATABASE_URL is not set."),
        (
            {"database_url": "postgresql+psycopg://gtf:password@db/gtf"},
            "GTF_DATABASE_URL is shorter than 16 characters.",
        ),
        ({"queue_url": ""}, "GTF_QUEUE_URL is not set"),
        ({"queue_url": "redis://redis/0"}, "The queue's password, in GTF_QUEUE_URL is not set."),
        ({"secrets_private_key": ""}, "GTF_SECRETS_PRIVATE_KEY is not set"),
        ({"secrets_private_key": "MARKER-not-a-key"}, "GTF_SECRETS_PRIVATE_KEY is not a key made by"),
        (
            {"secrets_private_key": sealing.new_key_pair()[1]},
            "GTF_SECRETS_PRIVATE_KEY is not the pair of GTF_SECRETS_PUBLIC_KEY",
        ),
    ],
)
def test_each_unsafe_worker_setting_is_found_and_named_and_no_finding_holds_a_secret(changed: dict, says: str) -> None:
    """One thing wrong: one finding, naming the setting, with no marker in it."""
    (found,) = production.worker_findings(dataclasses.replace(SAFE, **changed), {"celery"})
    assert says in found and "MARKER" not in found


def test_the_queues_a_worker_is_started_on_are_read_from_its_command_line() -> None:
    """Each way Celery takes them. None named: none known."""
    assert production.queues_named(["celery", "worker", "--queues=builds", "--concurrency=1"]) == {"builds"}
    assert production.queues_named(["celery", "worker", "--queues", "runs,celery"]) == {"runs", "celery"}
    assert production.queues_named(["celery", "worker", "-Q", "builds"]) == {"builds"}
    assert production.queues_named(["celery", "worker", "-Qruns"]) == {"runs"}
    assert production.queues_named(["celery", "worker"]) == set()


def test_a_worker_in_production_does_not_load_on_an_unsafe_configuration(folder: Path) -> None:
    """What Celery loads is made only from settings that are safe; development is not checked."""
    from graph_task_factory.workers import main

    env = {
        "GTF_ENVIRONMENT": "production",
        "GTF_DATABASE_URL": SAFE.database_url,
        "GTF_QUEUE_URL": SAFE.queue_url,
        "GTF_SECRETS_PRIVATE_KEY": KEYS[1],
        "GTF_SECRETS_PUBLIC_KEY": KEYS[0],
    }
    assert main.checked(env, ["celery", "worker", "--queues=celery"]).environment == "production"
    with pytest.raises(UnsafeConfiguration) as refused:
        main.checked(env | {"GTF_QUEUE_URL": "redis://:MARKERq@redis/0"}, ["celery", "worker", "--queues=builds"])
    assert refused.value.service == "The worker" and len(refused.value.findings) == 2
    assert "MARKER" not in str(refused.value)
    assert main.checked(env | {"GTF_DATA_DIR": str(folder)}, ["celery", "worker", "--queues=builds"]).data_dir == folder
    assert (
        main.checked({"GTF_QUEUE_URL": "redis://redis/0"}, ["celery", "worker", "-Q", "builds"]).environment
        == "development"
    )
    with pytest.raises(SettingsError, match="GTF_ENVIRONMENT must be"):
        main.checked({"GTF_ENVIRONMENT": "live"}, [])


def test_the_reader_in_production_needs_its_token_and_a_closed_folder(folder: Path) -> None:
    """Safe: it is made. A short token, or a folder open to everyone: it is not, and the token is not said."""
    assert production.reader_findings(folder, TOKEN) == []
    assert reader_service.create_app(ReaderSettings(folder, TOKEN, environment="production")) is not None
    with pytest.raises(UnsafeConfiguration) as refused:
        reader_service.create_app(ReaderSettings(folder, "MARKERtok", environment="production"))
    assert refused.value.service == "The reader" and "MARKER" not in str(refused.value)
    assert "GTF_READER_TOKEN, which the reader must be shown, is shorter than 16 characters." in refused.value.findings
    folder.chmod(0o755)
    assert len(production.reader_findings(folder, "")) == 2
    assert reader_service.create_app(ReaderSettings(folder, "", environment="development")) is not None
    assert (
        ReaderSettings.from_env({"GTF_DATA_DIR": str(folder), "GTF_ENVIRONMENT": "production"}).environment
        == "production"
    )


def test_the_check_command_says_what_each_service_would_be_refused_for(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A runner with nothing set: every finding, exit 1. A reader and a builder that are safe: exit 0."""
    assert check.main(["runner"], {}) == 1
    said = capsys.readouterr().out
    assert said.startswith("The runner would not start in production:")
    for setting in ("GTF_DATABASE_URL", "GTF_QUEUE_URL", "GTF_SECRETS_PRIVATE_KEY", "GTF_DATA_DIR"):
        assert setting in said
    safe = {
        "GTF_DATABASE_URL": SAFE.database_url,
        "GTF_QUEUE_URL": SAFE.queue_url,
        "GTF_SECRETS_PRIVATE_KEY": KEYS[1],
        "GTF_SECRETS_PUBLIC_KEY": KEYS[0],
        "GTF_DATA_DIR": str(folder),
        "GTF_READER_TOKEN": TOKEN,
    }
    assert check.main(["builder"], safe) == 0
    assert check.main(["reader"], safe) == 0
    assert check.main(["worker"], safe | {"GTF_READER_TOKEN": ""}) == 0
    assert capsys.readouterr().out.count("Nothing unsafe was found") == 3
    assert check.main(["reader"], {"GTF_READER_TOKEN": "MARKERtok"}) == 1
    assert "MARKER" not in capsys.readouterr().out


def test_a_runner_whose_gateway_is_plain_http_at_another_machine_is_refused_in_production(folder: Path) -> None:
    """The gateway's key and what is sent to models would cross the network in the clear. Over https, or on
    this machine, it starts; and the builder, which asks no model, is not held to it."""
    safe = dataclasses.replace(SAFE, data_dir=folder)
    plain = "http://gateway.example.com:4000"
    (found,) = production.worker_findings(safe, {"runs"}, plain)
    assert found.startswith("LITELLM_BASE_URL is plain HTTP to another machine")
    assert production.worker_findings(safe, {"runs"}, "https://gateway.example.com") == []
    assert production.worker_findings(safe, {"runs"}, "http://host.docker.internal:4000") == []
    assert production.worker_findings(safe, {"builds"}, plain) == []
    env = {"GTF_DATABASE_URL": SAFE.database_url, "GTF_QUEUE_URL": SAFE.queue_url, "GTF_SECRETS_PRIVATE_KEY": KEYS[1]}
    env |= {"GTF_DATA_DIR": str(folder), "LITELLM_BASE_URL": plain}
    assert check.main(["runner"], env) == 1 and check.main(["builder"], env) == 0


def test_a_worker_takes_jobs_from_the_queue_and_no_commands() -> None:
    """Anyone with the queue's password could tell a worker to shut down or to listen elsewhere. It does not
    listen for that."""
    from graph_task_factory.workers.app import make_app

    assert make_app(SAFE).conf.worker_enable_remote_control is False
