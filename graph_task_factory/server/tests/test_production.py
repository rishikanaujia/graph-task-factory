"""The API in production: what it refuses to start on, and that it says every reason and no secret."""

# A fixture of the records' tests is imported and then named as an argument.
# ruff: noqa: F811

from __future__ import annotations

import dataclasses
from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session as Db
from sqlalchemy.orm import sessionmaker

from graph_task_factory.dal import migrations
from graph_task_factory.dal.testing import session_factory  # noqa: F401
from graph_task_factory.server import admin, production
from graph_task_factory.server.app import create_app
from graph_task_factory.server.settings import Settings, SettingsError
from graph_task_factory.server.tests.conftest import SEALING_KEYS, RecordedJobs, StandInReader
from graph_task_factory.utils.production import UnsafeConfiguration

# Each secret carries a marker, so that a test can look for any of them in what is said.
DB_SECRET, QUEUE_SECRET, TOKEN = "MARKER-db-4f9a2c7e1b", "MARKER-queue-8d3e5a1f", "MARKER-token-2b7c9e4d6a"
SAFE = Settings(
    environment="production",
    database_url=f"postgresql+psycopg://gtf:{DB_SECRET}@db:5432/gtf",
    public_origin="https://tasks.example.com",
    queue_url=f"redis://:{QUEUE_SECRET}@redis:6379/0",
    reader_url="http://reader:8100",
    reader_token=TOKEN,
    secrets_public_key=SEALING_KEYS[0],
    forwarded_hops=1,
)


@pytest.fixture(autouse=True)
def account_is_the_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are of the settings. Which account a service connects as is asked of a real database, and
    is tested in `dal/tests/test_accounts.py`; here it is the services' own."""
    from graph_task_factory.dal import accounts

    monkeypatch.setattr(accounts, "findings", lambda _sessions: [])


def unreachable() -> Db:
    """A platform database that cannot be reached, whose error repeats its address and password."""
    raise OperationalError("SELECT 1", {}, Exception(f"could not connect to gtf:{DB_SECRET}@db"))


def unsafe(**changed: object) -> list[str]:
    return production.findings(dataclasses.replace(SAFE, **changed))


def test_a_safe_configuration_has_no_finding() -> None:
    """https, three long secrets, the sealing key, and a proxy counted."""
    assert production.findings(SAFE) == []


@pytest.mark.parametrize(
    ("changed", "says"),
    [
        ({"public_origin": "http://tasks.example.com"}, "GTF_PUBLIC_ORIGIN is not https"),
        ({"public_origin": "http://localhost:3000"}, "GTF_PUBLIC_ORIGIN is not https"),
        ({"database_url": ""}, "GTF_DATABASE_URL is not set."),
        (
            {"database_url": "postgresql+psycopg://gtf@db/gtf"},
            "The platform database's password, in GTF_DATABASE_URL is not set.",
        ),
        (
            {"database_url": "postgresql+psycopg://gtf:postgres@db/gtf"},
            "GTF_DATABASE_URL is shorter than 16 characters.",
        ),
        ({"queue_url": ""}, "GTF_QUEUE_URL is not set"),
        ({"queue_url": "redis://redis:6379/0"}, "The queue's password, in GTF_QUEUE_URL is not set."),
        (
            {"queue_url": "redis://:xxxxxxxxxxxxxxxxxxxx@redis/0"},
            "GTF_QUEUE_URL is a well-known value or is easily guessed.",
        ),
        ({"reader_token": ""}, "GTF_READER_TOKEN, which the API shows the reader, is not set."),
        ({"reader_token": "short"}, "GTF_READER_TOKEN, which the API shows the reader, is shorter than 16 characters."),
        ({"secrets_public_key": ""}, "GTF_SECRETS_PUBLIC_KEY is not set"),
        ({"forwarded_hops": 0}, "GTF_FORWARDED_HOPS is 0"),
    ],
)
def test_each_unsafe_setting_is_found_and_named(changed: dict, says: str) -> None:
    """One thing wrong: one finding, naming the setting."""
    (found,) = unsafe(**changed)
    assert says in found


def test_every_finding_is_given_at_once_and_none_holds_a_secrets_value() -> None:
    """Everything wrong at once, with each secret weak but marked: all are found, and no marker is in what is said."""
    weak = {"database_url": "postgresql+psycopg://gtf:MARKERdb@db/gtf", "queue_url": "redis://:MARKERq@redis/0"}
    found = unsafe(
        public_origin="http://x.example", reader_token="MARKERtok", secrets_public_key="", forwarded_hops=0, **weak
    )
    assert len(found) == 6
    assert "MARKER" not in "\n".join(found)
    with pytest.raises(UnsafeConfiguration) as refused:
        production.refuse(dataclasses.replace(SAFE, reader_token="MARKERtok"), unreachable)  # type: ignore[arg-type]
    assert "MARKER" not in str(refused.value) and len(refused.value.findings) == 2


def test_the_tables_must_be_at_this_versions_migration_and_a_database_that_cannot_be_asked_is_a_finding(
    db: Db, session_factory: sessionmaker[Db]
) -> None:
    """At the migration the code needs: nothing. Behind it: said, with both. Never migrated: said. Not
    reachable: a finding that holds nothing of the error, which can repeat the address and its password."""
    needed = migrations.needed()
    assert needed and migrations.current(db) == needed
    assert production.database_findings(session_factory) == []
    db.execute(text("UPDATE alembic_version SET version_num = '0003'"))
    assert production.database_findings(session_factory) == [
        f"The platform database is at migration 0003; this version needs {needed}. Run `alembic upgrade head`."
    ]
    db.execute(text("DELETE FROM alembic_version"))
    assert "is not migrated; this version needs" in production.database_findings(session_factory)[0]

    (found,) = production.database_findings(unreachable)  # type: ignore[arg-type]
    assert found == "The platform database could not be asked which migration it is at (OperationalError)."


def test_the_api_does_not_start_in_production_on_an_unsafe_configuration_and_does_on_a_safe_one(
    db: Db, session_factory: sessionmaker[Db], jobs: RecordedJobs, reader: StandInReader
) -> None:
    """Production with plain HTTP: no application is made. The same in development: made. Production and safe: made."""
    given = {"session_factory": session_factory, "jobs": jobs, "reader": reader}
    plain = dataclasses.replace(SAFE, public_origin="http://tasks.example.com")
    with pytest.raises(UnsafeConfiguration, match="GTF_PUBLIC_ORIGIN is not https"):
        create_app(plain, **given)
    assert create_app(dataclasses.replace(plain, environment="development"), **given) is not None
    assert create_app(SAFE, **given) is not None


def test_the_environment_is_read_from_its_setting_and_a_mistyped_one_stops_the_api() -> None:
    """Unset: development. "production": production. "prod": the settings are refused."""
    assert Settings.from_env({}).environment == "development"
    assert Settings.from_env({"GTF_ENVIRONMENT": "production"}).environment == "production"
    with pytest.raises(SettingsError, match="GTF_ENVIRONMENT must be development or production"):
        Settings.from_env({"GTF_ENVIRONMENT": "prod"})


def test_check_config_prints_every_finding_exits_1_and_says_so_when_nothing_is_wrong(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever the environment is, it answers "would this start in production?"."""
    assert admin.check_config({"GTF_PUBLIC_ORIGIN": "http://localhost:3000", "GTF_READER_TOKEN": "MARKERtok"}) == 1
    said = capsys.readouterr().out
    assert said.startswith("The API would not start in production:")
    for setting in (
        "GTF_PUBLIC_ORIGIN",
        "GTF_DATABASE_URL",
        "GTF_QUEUE_URL",
        "GTF_READER_TOKEN",
        "GTF_SECRETS_PUBLIC_KEY",
    ):
        assert f"  - {setting}" in said or setting in said
    assert "MARKER" not in said

    safe: Callable[..., list[str]] = lambda _factory: []  # noqa: E731
    monkeypatch.setattr(production, "database_findings", safe)
    env = {
        "GTF_ENVIRONMENT": "production",
        "GTF_PUBLIC_ORIGIN": SAFE.public_origin,
        "GTF_DATABASE_URL": SAFE.database_url,
        "GTF_QUEUE_URL": SAFE.queue_url,
        "GTF_READER_TOKEN": TOKEN,
        "GTF_SECRETS_PUBLIC_KEY": SEALING_KEYS[0],
        "GTF_FORWARDED_HOPS": "1",
    }
    assert admin.check_config(env) == 0
    assert capsys.readouterr().out == "Nothing unsafe was found in the API's configuration.\n"
    assert admin.check_config({"GTF_ENVIRONMENT": "prod"}) == 1
    assert "GTF_ENVIRONMENT must be" in capsys.readouterr().err


def test_production_refuses_an_allow_list_that_covers_this_machine_and_cookies_are_secure_over_https_anywhere() -> None:
    """Everything allowed, or the local addresses: a person who may add a connection could point one at the
    platform's own database. And an application opened over https on this machine itself sends its cookie
    only over TLS, where it was sent in the clear too."""
    from graph_task_factory.utils.addresses import AllowedHosts

    (found,) = unsafe(allowed_hosts=AllowedHosts.parse("0.0.0.0/0"))
    assert "GTF_ALLOWED_DATABASE_HOSTS names 0.0.0.0/0" in found
    assert unsafe(allowed_hosts=AllowedHosts.parse("host.docker.internal, 10.2.0.0/16")) == []
    assert dataclasses.replace(SAFE, public_origin="https://localhost").secure_cookies
    assert dataclasses.replace(SAFE, public_origin="https://127.0.0.1:8443").secure_cookies
    assert not dataclasses.replace(SAFE, public_origin="http://localhost:3000").secure_cookies
    assert dataclasses.replace(SAFE, public_origin="http://tasks.example.com").secure_cookies


def test_production_bounds_the_proxies_counted_the_shortest_password_and_a_queue_without_tls() -> None:
    """Told of more proxies than there are, the API would believe an address a caller wrote. A password of eight
    characters is one people choose to be short. A queue on another machine reached without TLS carries its
    password and every job in the clear; the installation's own, named by one word, crosses no network."""
    (hops,) = unsafe(forwarded_hops=9)
    assert hops.startswith("GTF_FORWARDED_HOPS is 9")
    (short,) = unsafe(password_min_length=8)
    assert short == "GTF_PASSWORD_MIN_LENGTH is 8; in production it is at least 12."
    (queue,) = unsafe(queue_url=f"redis://:{QUEUE_SECRET}@queue.example.com:6379/0")
    assert queue.startswith("GTF_QUEUE_URL is redis:// without TLS to another machine") and "MARKER" not in queue
    assert unsafe(queue_url=f"rediss://:{QUEUE_SECRET}@queue.example.com:6379/0") == []
