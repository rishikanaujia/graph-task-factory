"""A connection test's life: started once, claimed once, finished once, and never left waiting for ever."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal import connection_tests as tests
from graph_task_factory.dal.connection_tests import AlreadyTesting, Patience
from graph_task_factory.dal.models import Connection, ConnectionTest, Workspace

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PATIENCE = Patience()


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def connection(db: Session) -> Connection:
    workspace = Workspace(name="Analytics", created_at=NOW)
    db.add(workspace)
    db.flush()
    made = Connection(
        workspace_id=workspace.id,
        name="Warehouse",
        type="postgresql",
        host="db.example.com",
        port=5432,
        database="shop",
        account="reader",
        sealed_password=b"sealed",
        key_fingerprint="0123456789abcdef",
        created_at=NOW,
        changed_at=NOW,
    )
    db.add(made)
    db.commit()
    return made


def test_a_connection_has_one_unfinished_test_at_a_time(db: Session, connection: Connection) -> None:
    """A second start while one is queued or running is refused, and what the caller did before it is kept."""
    first = tests.start(db, connection.id, None, NOW, PATIENCE)
    db.commit()
    connection.name = "Renamed"
    with pytest.raises(AlreadyTesting):
        tests.start(db, connection.id, None, later(5), PATIENCE)
    db.commit()
    assert db.get(Connection, connection.id).name == "Renamed"
    assert tests.claim(db, first.id, later(6), PATIENCE) is not None
    with pytest.raises(AlreadyTesting):
        tests.start(db, connection.id, None, later(7), PATIENCE)


def test_the_database_itself_refuses_a_second_unfinished_test(db: Session, connection: Connection) -> None:
    """Two requests arriving together cannot both add one: the index refuses the second whatever the code does."""
    db.add(ConnectionTest(connection_id=connection.id, status="queued", requested_at=NOW))
    db.commit()
    db.add(ConnectionTest(connection_id=connection.id, status="running", requested_at=NOW))
    with pytest.raises(IntegrityError, match="uq_connection_tests_one_unfinished"):
        db.commit()
    db.rollback()
    db.add(ConnectionTest(connection_id=connection.id, status="failed", requested_at=NOW))
    db.commit()


def test_a_test_is_claimed_by_one_caller_only(db: Session, connection: Connection) -> None:
    """The first claim gets the test, now running; a second delivery of the same test finds nothing to take."""
    test = tests.start(db, connection.id, None, NOW, PATIENCE)
    db.commit()
    claimed = tests.claim(db, test.id, later(2), PATIENCE)
    assert claimed is not None and claimed.status == "running" and claimed.claimed_at == later(2)
    assert tests.claim(db, test.id, later(3), PATIENCE) is None


def test_a_result_is_written_once_and_a_finished_test_can_be_followed_by_another(
    db: Session, connection: Connection
) -> None:
    """Finishing writes what was found; finishing again writes nothing; the connection can then be tested again."""
    test = tests.claim(db, tests.start(db, connection.id, None, NOW, PATIENCE).id, later(1), PATIENCE)
    assert test is not None
    assert tests.finish(db, test, later(2), succeeded=True, outcome="ok", detail="Connected.", tables=3, views=1)
    assert not tests.finish(db, test, later(3), succeeded=False, outcome="other", detail="Too late.")
    db.commit()
    db.refresh(test)
    assert (test.status, test.outcome, test.tables, test.finished_at) == ("succeeded", "ok", 3, later(2))
    assert tests.as_read(test, later(9999), PATIENCE) == ("succeeded", "ok", "Connected.")
    assert tests.start(db, connection.id, None, later(4), PATIENCE).status == "queued"


def test_a_test_nobody_picked_up_reads_as_failed_and_cannot_be_claimed_late(
    db: Session, connection: Connection
) -> None:
    """After a minute in the queue it is shown as failed with nothing having written that, and no worker takes it."""
    test = tests.start(db, connection.id, None, NOW, PATIENCE)
    db.commit()
    assert tests.as_read(test, later(59), PATIENCE) == ("queued", None, "")
    status, outcome, detail = tests.as_read(test, later(61), PATIENCE)
    assert (status, outcome) == ("failed", tests.NOT_PICKED_UP) and "60 seconds" in detail
    assert test.status == "queued"
    assert tests.claim(db, test.id, later(61), PATIENCE) is None


def test_starting_again_closes_a_test_that_waited_too_long(db: Session, connection: Connection) -> None:
    """The next start writes the abandoned test as failed and takes its place: nothing had to sweep it first."""
    abandoned = tests.claim(db, tests.start(db, connection.id, None, NOW, PATIENCE).id, later(1), PATIENCE)
    assert abandoned is not None
    db.commit()
    assert tests.as_read(abandoned, later(122), PATIENCE)[:2] == ("failed", tests.DID_NOT_FINISH)
    fresh = tests.start(db, connection.id, None, later(122), PATIENCE)
    db.commit()
    db.refresh(abandoned)
    assert (abandoned.status, abandoned.outcome, abandoned.finished_at) == ("failed", tests.DID_NOT_FINISH, later(122))
    assert fresh.status == "queued"
    # The worker that was running it comes back late: its result is not written.
    assert not tests.finish(db, abandoned, later(130), succeeded=True, outcome="ok", detail="Connected.")
    db.commit()
    db.refresh(abandoned)
    assert abandoned.outcome == tests.DID_NOT_FINISH


def test_a_test_that_was_never_handed_over_is_marked_failed(db: Session, connection: Connection) -> None:
    """When the job cannot be sent, the queued test is closed with that reason and another can be started."""
    test = tests.start(db, connection.id, None, NOW, PATIENCE)
    tests.fail_unstarted(db, test, NOW, tests.COULD_NOT_BE_QUEUED, "The job queue could not be reached.")
    db.commit()
    db.refresh(test)
    assert (test.status, test.outcome) == ("failed", tests.COULD_NOT_BE_QUEUED)
    assert tests.claim(db, test.id, later(1), PATIENCE) is None
    tests.start(db, connection.id, None, later(1), PATIENCE)


def test_deleting_a_connection_removes_its_tests_and_a_workspace_its_connections(
    db: Session, connection: Connection
) -> None:
    """Nothing of a connection is left behind in the database, its sealed password included."""
    tests.start(db, connection.id, None, NOW, PATIENCE)
    db.commit()
    db.delete(db.get(Workspace, connection.workspace_id))
    db.commit()
    assert db.scalars(select(Connection)).all() == []
    assert db.scalars(select(ConnectionTest)).all() == []


def test_a_connection_is_one_of_the_offered_types_with_a_name_of_its_own(db: Session, connection: Connection) -> None:
    """The database refuses a type the application does not offer, SQLite among them, and a second use of a name."""
    fields = {c.name: getattr(connection, c.name) for c in Connection.__table__.columns if c.name != "id"}
    db.add(Connection(**(fields | {"name": "A file", "type": "sqlite"})))
    with pytest.raises(IntegrityError, match="ck_connections_type"):
        db.commit()
    db.rollback()
    db.add(Connection(**fields))
    with pytest.raises(IntegrityError, match="uq_connections_workspace_id"):
        db.commit()
    db.rollback()


def test_patience_comes_from_the_environment() -> None:
    """Both limits are settings in seconds; text that is not a number of at least 1 is refused by name."""
    assert Patience.from_env({}) == Patience()
    read = Patience.from_env({"GTF_TEST_QUEUED_SECONDS": "5", "GTF_TEST_RUNNING_SECONDS": " 300 "})
    assert (read.queued.seconds, read.running.seconds) == (5, 300)
    for bad in ("0", "soon", "-3", "1.5"):
        with pytest.raises(ValueError, match="GTF_TEST_QUEUED_SECONDS"):
            Patience.from_env({"GTF_TEST_QUEUED_SECONDS": bad})


def test_a_catalogue_is_replaced_whole_and_a_scope_is_chosen_from_it(db: Session, connection: Connection) -> None:
    """Each successful test's list takes the place of the last, by name; a scope may name only what is in it."""
    from graph_task_factory.dal import scopes
    from graph_task_factory.dal.models import Catalogue, Scope

    def listed(*names: str) -> list[dict]:
        return [{"name": n, "is_view": False, "columns": 3, "rows": 10, "rows_exact": False} for n in names]

    with pytest.raises(scopes.NothingOnOffer):
        scopes.set_scope(db, connection.id, ["orders"], None, NOW)
    scopes.keep_catalogue(db, connection.id, NOW, listed("orders", "customers", "regions"))
    scopes.keep_catalogue(db, connection.id, later(60), listed("orders", "customers"))
    db.commit()
    catalogue = db.get(Catalogue, connection.id)
    assert [t["name"] for t in catalogue.tables] == ["customers", "orders"]
    assert catalogue.read_at == later(60) and catalogue.truncated is False

    scope = scopes.set_scope(db, connection.id, ["orders", "customers", "orders"], None, later(61))
    assert scope.tables == ["customers", "orders"]
    with pytest.raises(scopes.UnknownTables) as raised:
        scopes.set_scope(db, connection.id, ["orders", "regions", "nowhere"], None, later(62))
    assert raised.value.names == ["nowhere", "regions"]
    db.commit()
    assert db.get(Scope, connection.id).tables == ["customers", "orders"], "a refused scope changes nothing"
    assert scopes.chosen(db, [connection.id]) == {connection.id: ["customers", "orders"]}
    assert scopes.chosen(db, []) == {}

    # The database loses a table: the scope keeps its name, and it is reported as missing.
    scopes.keep_catalogue(db, connection.id, later(120), listed("orders"))
    db.expire_all()
    assert scopes.missing_from(db.get(Catalogue, connection.id), scope.tables) == ["customers"]
    scopes.forget_catalogue(db, connection.id)
    db.expire_all()
    assert db.get(Catalogue, connection.id) is None
    assert scopes.missing_from(None, scope.tables) == ["customers", "orders"]


def test_a_catalogue_longer_than_a_person_reads_is_cut_and_says_so(
    db: Session, connection: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past the limit the first names are kept, in order, and the catalogue records that the database had more."""
    from graph_task_factory.dal import scopes
    from graph_task_factory.dal.models import Catalogue

    monkeypatch.setattr(scopes, "MAX_LISTED", 3)
    names = ["t5", "t1", "t4", "t2", "t3"]
    scopes.keep_catalogue(db, connection.id, NOW, [{"name": n, "is_view": False, "columns": 1} for n in names])
    catalogue = db.get(Catalogue, connection.id)
    assert [t["name"] for t in catalogue.tables] == ["t1", "t2", "t3"] and catalogue.truncated is True
