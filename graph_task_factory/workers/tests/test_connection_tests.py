"""The job that tests a connection: what it hands the engine, what it writes, and every way it can be stopped."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import connection_tests as tests
from graph_task_factory.dal.models import DATABASE_TYPES, Catalogue, Connection, ConnectionTest
from graph_task_factory.engine.connection_check import ConnectionCheck, Listed, Outcome
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, WriteAccess
from graph_task_factory.utils import sealing
from graph_task_factory.utils.addresses import AllowedHosts
from graph_task_factory.workers.connection_tests import run_connection_test
from graph_task_factory.workers.settings import SettingsError, WorkerSettings
from graph_task_factory.workers.tests.conftest import KEYS, NOW, PASSWORD

PUBLIC_ADDRESS = "93.184.216.34"
GOOD = ConnectionCheck(
    outcome=Outcome.OK,
    detail="Connected. 9 tables and 1 view can be read.",
    tables=9,
    views=1,
    write_access=WriteAccess(can_write=False, reason="The account cannot create in schema sales"),
    encrypted=True,
    server_version="16.4",
    seconds=0.21,
    queries=7,
    listed=(
        Listed(name="orders", is_view=False, columns=6, rows=1200, rows_exact=False),
        Listed(name="active_customers", is_view=True, columns=2),
    ),
)


def resolve(_host: str, _port: int) -> list[str]:
    return [PUBLIC_ADDRESS]


class Engine:
    """Stands in for the engine's check: remembers what it was given and answers as told."""

    def __init__(self, answer: ConnectionCheck | Exception = GOOD) -> None:
        self.answer = answer
        self.given: list[ConnectionSettings] = []

    def __call__(self, settings: ConnectionSettings) -> ConnectionCheck:
        self.given.append(settings)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def queued(db: Session, make_connection: Callable[..., Connection]) -> Callable[..., ConnectionTest]:
    def make(**changes: object) -> ConnectionTest:
        connection = make_connection(**changes)
        test = tests.start(db, connection.id, None, NOW, tests.Patience())
        db.commit()
        return test

    return make


def run(
    factory: sessionmaker[Session], test: ConnectionTest, settings: WorkerSettings, engine: Engine, **options: object
) -> bool:
    return run_connection_test(
        factory, test.id, settings, check=engine, **({"resolve": resolve, "now": lambda: NOW} | options)
    )


def test_a_good_connection_is_tested_and_what_was_found_is_stored(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """The engine is given the checked address, the opened password and the connection's fields; its result is kept."""
    test, engine = queued(), Engine()
    assert run(session_factory, test, settings, engine) is True
    (given,) = engine.given
    assert given.host == PUBLIC_ADDRESS, "the address that was checked, not the name"
    assert given.password.get_secret_value() == PASSWORD
    assert (given.type, given.port, given.database, given.schema_name, given.user, given.encrypted) == (
        DatabaseType.POSTGRESQL,
        5432,
        "shop",
        "sales",
        "reader",
        True,
    )
    db.refresh(test)
    assert (test.status, test.outcome, test.detail) == ("succeeded", "ok", GOOD.detail)
    assert (test.tables, test.views, test.can_write, test.was_encrypted) == (9, 1, False, True)
    assert (test.write_reason, test.server_version, test.seconds) == (GOOD.write_access.reason, "16.4", 0.21)
    assert test.claimed_at == NOW and test.finished_at == NOW


def test_a_test_that_connects_keeps_the_tables_it_read_and_one_that_does_not_keeps_the_last(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """The catalogue is what the latest successful test read. A later test that fails to connect leaves it alone."""
    test = queued()
    assert run(session_factory, test, settings, Engine()) is True
    catalogue = db.get(Catalogue, test.connection_id)
    assert catalogue.read_at == NOW and catalogue.truncated is False
    assert catalogue.tables == [
        {"name": "active_customers", "is_view": True, "columns": 2, "rows": None, "rows_exact": False},
        {"name": "orders", "is_view": False, "columns": 6, "rows": 1200, "rows_exact": False},
    ]

    again = tests.start(db, test.connection_id, None, NOW + timedelta(seconds=5), tests.Patience())
    db.commit()
    refused = ConnectionCheck(outcome=Outcome.SIGN_IN_REFUSED, detail="PostgreSQL: password authentication failed")
    assert run(session_factory, again, settings, Engine(refused), now=lambda: NOW + timedelta(seconds=6)) is True
    db.expire_all()
    assert [t["name"] for t in db.get(Catalogue, test.connection_id).tables] == ["active_customers", "orders"]
    assert db.get(Catalogue, test.connection_id).read_at == NOW


def test_a_result_that_is_not_written_keeps_no_catalogue_either(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """A late result is dropped whole: what it read does not replace what a scope is chosen from."""
    test = queued()

    def slow(_settings: ConnectionSettings) -> ConnectionCheck:
        with session_factory() as other:
            tests.start(other, test.connection_id, None, NOW + timedelta(seconds=200), tests.Patience())
            other.commit()
        return GOOD

    assert (
        run_connection_test(session_factory, test.id, settings, check=slow, resolve=resolve, now=lambda: NOW) is False
    )
    assert db.get(Catalogue, test.connection_id) is None


def test_what_the_engine_could_not_do_is_stored_as_its_reason(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """A refused sign-in ends the test as failed with the engine's word for it and its sentence."""
    test = queued()
    refused = ConnectionCheck(outcome=Outcome.SIGN_IN_REFUSED, detail="PostgreSQL: password authentication failed")
    assert run(session_factory, test, settings, Engine(refused)) is True
    db.refresh(test)
    assert (test.status, test.outcome, test.detail) == ("failed", "sign_in_refused", refused.detail)
    assert test.tables is None and test.can_write is None and test.write_reason == ""


@pytest.mark.parametrize(
    ("host", "found", "allowed", "outcome"),
    [
        ("db.internal", ["10.1.2.3"], "", tests.ADDRESS_NOT_ALLOWED),
        ("127.0.0.1", [], "", tests.ADDRESS_NOT_ALLOWED),
        # Saved when the name was public; it resolves to the metadata service now.
        ("db.example.com", ["169.254.169.254"], "db.example.com", tests.ADDRESS_NOT_ALLOWED),
        ("db.example.com", [], "", "name_not_found"),
        ("not a host", [], "", tests.BAD_ADDRESS),
    ],
)
def test_an_address_is_checked_again_before_anything_connects(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    queued: Callable[..., ConnectionTest],
    host: str,
    found: list[str],
    allowed: str,
    outcome: str,
) -> None:
    """Whatever was accepted when it was saved, an address refused now ends the test before the engine runs."""
    test, engine = queued(host=host), Engine()
    settings = WorkerSettings(settings.database_url, settings.secrets_private_key, AllowedHosts.parse(allowed))
    assert run(session_factory, test, settings, engine, resolve=lambda _h, _p: found) is True
    assert engine.given == []
    db.refresh(test)
    assert (test.status, test.outcome) == ("failed", outcome) and test.detail


def test_a_private_address_the_installation_named_is_tested(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """With the network listed in the settings, the same private host goes through to the engine."""
    test, engine = queued(host="db.internal"), Engine()
    settings = WorkerSettings(settings.database_url, settings.secrets_private_key, AllowedHosts.parse("10.1.0.0/16"))
    assert run(session_factory, test, settings, engine, resolve=lambda _h, _p: ["10.1.2.3"]) is True
    assert engine.given[0].host == "10.1.2.3"
    db.refresh(test)
    assert test.status == "succeeded"


def test_a_password_that_cannot_be_opened_ends_the_test_without_connecting(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """Another installation's key, a password copied from another connection, or no key at all: nothing connects."""
    other_private = sealing.new_key_pair()[1]
    moved = sealing.seal(KEYS[0], "some-other-connection", PASSWORD)
    for private, changes in ((other_private, {}), (KEYS[1], {"sealed_password": moved}), ("", {})):
        test, engine = queued(**changes), Engine()
        assert run(session_factory, test, WorkerSettings(settings.database_url, private), engine) is True
        assert engine.given == []
        db.refresh(test)
        assert (test.status, test.outcome) == ("failed", tests.SECRET_UNREADABLE)
        assert "Enter the connection's password again" in test.detail and PASSWORD not in test.detail


def test_the_same_test_delivered_twice_is_carried_out_once(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """The second delivery finds nothing to claim: the engine is not called again and the result stands."""
    test, engine = queued(), Engine()
    assert run(session_factory, test, settings, engine) is True
    assert run(session_factory, test, settings, engine) is False
    assert len(engine.given) == 1
    db.refresh(test)
    assert test.status == "succeeded"


def test_a_test_that_waited_too_long_or_is_gone_is_left_alone(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """A test already shown as "not picked up" is not run late; nor is one whose connection was deleted."""
    stale, engine = queued(), Engine()
    assert run(session_factory, stale, settings, engine, now=lambda: NOW + timedelta(seconds=61)) is False
    gone = queued()
    db.delete(db.get(Connection, gone.connection_id))
    db.commit()
    assert run(session_factory, gone, settings, engine) is False
    assert engine.given == []


def test_a_result_that_arrives_after_the_test_was_given_up_on_is_not_written(
    db: Session, session_factory: sessionmaker[Session], settings: WorkerSettings, queued: Callable[..., ConnectionTest]
) -> None:
    """While the engine is still working, the test times out and a new one is started. The late result is dropped."""
    test = queued()
    patience = tests.Patience()

    def slow(_settings: ConnectionSettings) -> ConnectionCheck:
        with session_factory() as other:
            tests.start(other, test.connection_id, None, NOW + timedelta(seconds=200), patience)
            other.commit()
        return GOOD

    assert (
        run_connection_test(session_factory, test.id, settings, check=slow, resolve=resolve, now=lambda: NOW) is False
    )
    db.refresh(test)
    assert (test.status, test.outcome) == ("failed", tests.DID_NOT_FINISH)


def test_a_failure_nobody_foresaw_still_ends_the_test_and_says_nothing_it_should_not(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    queued: Callable[..., ConnectionTest],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An exception out of the check: the test fails with a fixed sentence; its text is neither stored nor logged."""
    test = queued()
    caplog.set_level(logging.INFO)
    boom = RuntimeError(f"driver exploded while sending {PASSWORD}")
    assert run(session_factory, test, settings, Engine(boom)) is True
    db.refresh(test)
    assert (test.status, test.outcome) == ("failed", tests.UNEXPECTED)
    assert test.detail == "The test failed in a way that was not expected. The details are in the log."
    assert "RuntimeError" in caplog.text and "failed unexpectedly" in caplog.text
    assert PASSWORD not in caplog.text and "exploded" not in caplog.text


def test_the_password_is_in_no_log_line_and_no_stored_column(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    queued: Callable[..., ConnectionTest],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """After a test, the password is nowhere but sealed: not in the test's row, the log, or the settings' text."""
    test = queued()
    caplog.set_level(logging.DEBUG)
    run(session_factory, test, settings, Engine())
    db.refresh(test)
    stored = " ".join(str(getattr(test, c.name)) for c in ConnectionTest.__table__.columns)
    assert PASSWORD not in stored and PASSWORD not in caplog.text
    assert KEYS[1] not in repr(settings) and KEYS[1] not in caplog.text
    assert PASSWORD.encode() not in db.get(Connection, test.connection_id).sealed_password


def test_the_application_offers_only_database_types_the_engine_has_and_never_a_file() -> None:
    """The platform's own list stays inside the engine's, and SQLite, a path on the worker's disk, is not on it."""
    assert set(DATABASE_TYPES) <= {t.value for t in DatabaseType}
    assert "sqlite" not in DATABASE_TYPES


def test_the_workers_settings_come_from_the_environment() -> None:
    """The key, the allowed hosts and the limits are read; a bad entry is refused by the setting's name."""
    read = WorkerSettings.from_env(
        {
            "GTF_DATABASE_URL": "postgresql+psycopg://example",
            "GTF_SECRETS_PRIVATE_KEY": KEYS[1],
            "GTF_ALLOWED_DATABASE_HOSTS": "host.docker.internal, 10.0.0.0/8",
            "GTF_TEST_RUNNING_SECONDS": "90",
        }
    )
    assert read.secrets_private_key == KEYS[1] and read.allowed_hosts.names == {"host.docker.internal"}
    assert read.patience.running.seconds == 90
    assert WorkerSettings.from_env({}).allowed_hosts == AllowedHosts()
    for bad in ({"GTF_ALLOWED_DATABASE_HOSTS": "not a host"}, {"GTF_TEST_QUEUED_SECONDS": "never"}):
        with pytest.raises(SettingsError, match="GTF_"):
            WorkerSettings.from_env(bad)


@pytest.mark.skipif(os.environ.get("GTF_POSTGRES_TESTS") != "1", reason="set GTF_POSTGRES_TESTS=1 to run")
def test_live_a_real_database_is_tested_from_a_sealed_password(
    db: Session,
    session_factory: sessionmaker[Session],
    settings: WorkerSettings,
    make_connection: Callable[..., Connection],
) -> None:
    """Nothing replaced: a password sealed as the API would, opened by the job, and PostgreSQL really connected to."""
    host = os.environ.get("GTF_POSTGRES_HOST", "127.0.0.1")
    connection = make_connection(
        host=host,
        port=int(os.environ.get("GTF_POSTGRES_PORT", "5432")),
        database=os.environ.get("GTF_POSTGRES_DATABASE", ""),
        schema_name="",
        account=os.environ.get("GTF_POSTGRES_USER", ""),
        encrypted=os.environ.get("GTF_POSTGRES_TLS") == "1",
    )
    connection.sealed_password = sealing.seal(KEYS[0], str(connection.id), os.environ.get("GTF_POSTGRES_PASSWORD", ""))
    db.commit()

    refused = tests.start(db, connection.id, None, NOW, tests.Patience())
    db.commit()
    assert run_connection_test(session_factory, refused.id, settings, now=lambda: NOW) is True
    db.refresh(refused)
    if host in ("localhost", "127.0.0.1", "::1"):
        assert refused.outcome == tests.ADDRESS_NOT_ALLOWED, "this machine is not connected to until it is named"

    named = WorkerSettings(
        settings.database_url, settings.secrets_private_key, AllowedHosts.parse(f"{host}, 127.0.0.0/8")
    )
    test = tests.start(db, connection.id, None, NOW, tests.Patience())
    db.commit()
    assert run_connection_test(session_factory, test.id, named, now=lambda: NOW) is True
    db.refresh(test)
    # A database with no table in its default schema is a failed check, and still one that connected.
    assert test.outcome in ("ok", "nothing_readable"), test.detail
    assert test.server_version and test.can_write is not None and test.was_encrypted is not None
