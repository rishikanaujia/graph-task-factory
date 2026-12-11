"""Connections through the API: who may do what, what is refused, and where the password is and is not."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, scopes
from graph_task_factory.dal import connection_tests as tests
from graph_task_factory.dal.models import (
    AuditEntry,
    Catalogue,
    Connection,
    ConnectionTest,
    GraphBuild,
    Scope,
    StoreRemoval,
)
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import get_db
from graph_task_factory.server.jobs import CeleryJobs, JobsUnavailable, NoJobs
from graph_task_factory.server.settings import Settings, SettingsError
from graph_task_factory.server.tests.conftest import ORIGIN, SEALING_KEYS, RecordedJobs
from graph_task_factory.utils import sealing
from graph_task_factory.utils.jobs import BUILD_GRAPH, REMOVE_STORES, TEST_CONNECTION

DB_PASSWORD = "the-warehouse-password-91"
NEW = {
    "name": "Warehouse",
    "type": "postgresql",
    "host": "93.184.216.34",
    "port": 5432,
    "database": "shop",
    "schema_name": "sales",
    "account": "reader",
    "password": DB_PASSWORD,
}
NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}


@pytest.fixture(autouse=True)
def no_response_holds_the_password(client: TestClient) -> Iterator[None]:
    """Every response of every test here is searched for the password (APP-3, SEC-4)."""
    send = client.request

    def checked(*args: object, **kwargs: object):  # noqa: ANN202
        response = send(*args, **kwargs)
        assert DB_PASSWORD not in response.text, f"the password is in the answer to {args}"
        assert "sealed" not in response.text and "fingerprint" not in response.text
        return response

    client.request = checked  # type: ignore[method-assign]
    yield


@pytest.fixture
def base(team: dict) -> str:
    return f"/api/workspaces/{team['workspace'].id}/connections"


@pytest.fixture
def added(client: TestClient, base: str, sign_in: Callable[[str], None]) -> dict:
    """A connection added by the editor, who stays signed in."""
    sign_in("editor@example.com")
    response = client.post(base, json=NEW)
    assert response.status_code == 201, response.text
    return response.json()


def code(response) -> tuple[int, str]:  # noqa: ANN001
    return response.status_code, response.json()["error"]["code"]


def audit(db: Db) -> list[tuple[str, str, str]]:
    return [
        (e.actor, e.action, e.target) for e in db.scalars(select(AuditEntry).order_by(AuditEntry.at, AuditEntry.id))
    ]


def test_an_editor_adds_a_connection_and_its_first_test_is_sent(
    client: TestClient, db: Db, added: dict, jobs: RecordedJobs, team: dict
) -> None:
    """Saved with its password sealed, a test queued and handed to the workers, and both written to the audit log."""
    assert {k: added[k] for k in NEW if k != "password"} == {k: v for k, v in NEW.items() if k != "password"}
    assert added["encrypted"] is True, "encrypted unless the request says otherwise"
    test = added["latest_test"]
    assert (test["status"], test["outcome"], test["tables"], test["can_write"]) == ("queued", None, None, None)
    assert jobs.sent == [(TEST_CONNECTION, test["id"])]

    stored = db.get(Connection, uuid.UUID(added["id"]))
    assert DB_PASSWORD.encode() not in stored.sealed_password
    assert sealing.open_sealed(SEALING_KEYS[1], added["id"], stored.sealed_password) == DB_PASSWORD
    assert stored.key_fingerprint == sealing.fingerprint(SEALING_KEYS[0])
    assert (stored.created_by, stored.workspace_id) == (team["editor"].id, team["workspace"].id)

    entries = db.scalars(select(AuditEntry).where(AuditEntry.action.like("connection.%"))).all()
    assert sorted(e.action for e in entries) == ["connection.added", "connection.tested"]
    assert all(e.actor == "editor@example.com" and e.workspace_id == team["workspace"].id for e in entries)
    assert DB_PASSWORD not in str([e.details for e in entries])


def test_every_member_sees_the_connections_by_name_with_their_latest_test(
    client: TestClient, base: str, added: dict, sign_in: Callable[[str], None]
) -> None:
    """A viewer reads the list, one connection and its tests; none of them holds what it signs in with."""
    client.post(base, json=NEW | {"name": "Archive", "type": "mysql", "schema_name": "", "port": 3306})
    sign_in("viewer@example.com")
    listed = client.get(base).json()["connections"]
    assert [c["name"] for c in listed] == ["Archive", "Warehouse"]
    assert all(c["latest_test"]["status"] == "queued" for c in listed)
    one = client.get(f"{base}/{added['id']}")
    assert (one.status_code, one.json()["id"], one.json()["latest_test"]["id"]) == (
        200,
        added["id"],
        added["latest_test"]["id"],
    )
    history = client.get(f"{base}/{added['id']}/tests").json()["tests"]
    assert [t["id"] for t in history] == [added["latest_test"]["id"]]


ROUTES = [
    ("GET", "", None),
    ("POST", "", NEW),
    ("GET", "/{id}", None),
    ("PATCH", "/{id}", {"name": "Other"}),
    ("DELETE", "/{id}", None),
    ("POST", "/{id}/tests", None),
    ("GET", "/{id}/tests", None),
    ("GET", "/{id}/catalogue", None),
    ("GET", "/{id}/scope", None),
    ("PUT", "/{id}/scope", {"tables": []}),
    ("GET", "/{id}/builds", None),
    ("POST", "/{id}/builds", None),
    ("GET", "/{id}/builds/00000000-0000-0000-0000-000000000000", None),
    ("POST", "/{id}/builds/00000000-0000-0000-0000-000000000000/cancel", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_no_route_answers_without_a_session_or_to_someone_outside_the_workspace(
    client: TestClient,
    db: Db,
    base: str,
    added: dict,
    sign_in: Callable[[str], None],
    method: str,
    path: str,
    body: dict,
) -> None:
    """Signed out: 401. A person in another workspace: "not found", exactly as for a workspace that is not there."""
    url = base + path.format(id=added["id"])
    client.post("/api/auth/sign-out")
    assert code(client.request(method, url, json=body)) == (401, "not_signed_in")
    sign_in("outsider@example.com")
    refused = client.request(method, url, json=body)
    nowhere = client.request(method, url.replace(base.split("/")[3], str(uuid.uuid4())), json=body)
    assert (refused.status_code, refused.json()) == (404, NOT_FOUND) == (nowhere.status_code, nowhere.json())
    assert db.get(Connection, uuid.UUID(added["id"])).name == "Warehouse"


@pytest.mark.parametrize(("method", "path", "body"), [r for r in ROUTES if r[0] != "GET"])
def test_a_viewer_can_change_nothing(
    client: TestClient,
    db: Db,
    base: str,
    added: dict,
    sign_in: Callable[[str], None],
    method: str,
    path: str,
    body: dict,
) -> None:
    """Adding, changing, deleting and testing need the editor role; a viewer is told so, and nothing happens."""
    sign_in("viewer@example.com")
    before = audit(db)
    assert code(client.request(method, base + path.format(id=added["id"]), json=body)) == (403, "not_allowed")
    assert audit(db) == before and db.scalars(select(Connection)).one().name == "Warehouse"


def test_a_connection_of_another_workspace_is_not_found_from_this_one(
    client: TestClient, base: str, added: dict, team: dict, sign_in: Callable[[str], None]
) -> None:
    """A member of one workspace cannot reach another's connection by putting its id under their own workspace."""
    sign_in("outsider@example.com")
    theirs = f"/api/workspaces/{team['other'].id}/connections"
    paths = (
        ("GET", ""),
        ("PATCH", ""),
        ("DELETE", ""),
        ("POST", "/tests"),
        ("GET", "/tests"),
        ("GET", "/catalogue"),
        ("GET", "/scope"),
        ("PUT", "/scope"),
        ("GET", "/builds"),
        ("POST", "/builds"),
    )
    for method, path in paths:
        body = {"tables": []} if path == "/scope" else {"name": "Mine now"}
        answer = client.request(method, f"{theirs}/{added['id']}{path}", json=body)
        assert (answer.status_code, answer.json()) == (404, NOT_FOUND)
    assert client.get(f"{theirs}/not-an-id").status_code == 404
    assert client.get(theirs).json() == {"connections": []}


@pytest.mark.parametrize(
    ("changes", "expected", "said"),
    [
        ({"type": "sqlite"}, "invalid_connection", "mysql, postgresql"),
        ({"type": "oracle"}, "invalid_connection", "The type must be one of"),
        ({"name": "   "}, "invalid_connection", "The name is needed"),
        ({"name": "x" * 129}, "invalid_connection", "at most 128"),
        ({"database": ""}, "invalid_connection", "The database is needed"),
        ({"account": "re\nader"}, "invalid_connection", "cannot be used"),
        ({"password": ""}, "invalid_connection", "The password is needed"),
        ({"password": "p" * 1025}, "invalid_connection", "at most 1,024"),
        ({"type": "mysql"}, "invalid_connection", "Only a PostgreSQL connection has a schema"),
        ({"host": "192.168.1.9"}, "address_not_allowed", "GTF_ALLOWED_DATABASE_HOSTS"),
        ({"host": "127.0.0.1"}, "address_not_allowed", "GTF_ALLOWED_DATABASE_HOSTS"),
        ({"host": "169.254.169.254"}, "address_not_allowed", "never connects"),
        ({"host": "db/../etc"}, "bad_address", "host name or an IP address"),
        ({"port": 22}, "bad_address", "The port must be"),
    ],
)
def test_a_connection_that_cannot_be_used_is_refused_with_the_reason(
    client: TestClient,
    db: Db,
    base: str,
    sign_in: Callable[[str], None],
    jobs: RecordedJobs,
    changes: dict,
    expected: str,
    said: str,
) -> None:
    """Each refusal says which field and why, and nothing is saved, tested or written to the audit log."""
    sign_in("editor@example.com")
    before = audit(db)
    answer = client.post(base, json=NEW | changes)
    assert code(answer) == (422, expected)
    assert said in answer.json()["error"]["message"]
    assert db.scalars(select(Connection)).all() == [] and jobs.sent == [] and audit(db) == before


def test_a_private_address_the_installation_named_is_accepted(
    client: TestClient, base: str, sign_in: Callable[[str], None]
) -> None:
    """The tests' settings name 10.1.0.0/16: a host in it is saved, one beside it is not."""
    sign_in("editor@example.com")
    assert client.post(base, json=NEW | {"host": "10.1.2.3"}).status_code == 201
    assert code(client.post(base, json=NEW | {"name": "Next door", "host": "10.2.2.3"})) == (422, "address_not_allowed")


def test_a_name_is_used_once_in_a_workspace(client: TestClient, base: str, added: dict) -> None:
    """A second connection of the same name is refused; the first is untouched."""
    assert code(client.post(base, json=NEW | {"host": "93.184.216.35"})) == (409, "name_taken")
    assert [c["host"] for c in client.get(base).json()["connections"]] == ["93.184.216.34"]


def test_a_request_with_unknown_or_missing_fields_gets_the_fixed_answer(
    client: TestClient, base: str, sign_in: Callable[[str], None]
) -> None:
    """A request that is not in the expected form is refused without repeating any of it."""
    sign_in("editor@example.com")
    for body in (NEW | {"sealed_password": "x"}, {k: v for k, v in NEW.items() if k != "host"}, NEW | {"port": "x"}):
        assert code(client.post(base, json=body)) == (422, "invalid_request")


def test_without_a_key_nothing_is_saved(db: Db, team: dict, settings: Settings, jobs: RecordedJobs) -> None:
    """No key for sealing: adding a connection is refused, with what to do about it, and no row is written (SEC-2)."""
    from dataclasses import replace

    app = create_app(replace(settings, secrets_public_key=""), session_factory=lambda: db, jobs=jobs)  # type: ignore[arg-type]
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app, headers={"Origin": ORIGIN}) as keyless:
        keyless.post("/api/auth/sign-in", json={"email": "editor@example.com", "password": "a long enough password"})
        answer = keyless.post(f"/api/workspaces/{team['workspace'].id}/connections", json=NEW)
        assert code(answer) == (503, "secrets_not_configured")
        assert "gtf-admin new-secret-key" in answer.json()["error"]["message"]
        assert keyless.get("/api/health").json()["sealing_ready"] is False
    assert db.scalars(select(Connection)).all() == [] and jobs.sent == []


def test_a_connection_is_saved_even_when_its_test_cannot_be_sent(
    client: TestClient, db: Db, base: str, sign_in: Callable[[str], None], jobs: RecordedJobs
) -> None:
    """The queue is down: the connection is kept, its test is failed at once with that reason, never left queued."""
    sign_in("editor@example.com")
    jobs.down = True
    answer = client.post(base, json=NEW)
    assert answer.status_code == 201
    test = answer.json()["latest_test"]
    assert (test["status"], test["outcome"]) == ("failed", tests.COULD_NOT_BE_QUEUED)
    assert "job queue is not answering" in test["detail"] and test["finished_at"]
    assert client.get("/api/health").json()["queue_ready"] is False
    # Asked for directly, the same failure is the answer itself; and it does not block the next one.
    again = client.post(f"{base}/{answer.json()['id']}/tests")
    assert code(again) == (503, "queue_unavailable")
    jobs.down = False
    assert client.post(f"{base}/{answer.json()['id']}/tests").status_code == 202
    assert [t.status for t in db.scalars(select(ConnectionTest).order_by(ConnectionTest.requested_at))] == [
        "failed",
        "failed",
        "queued",
    ]


def test_a_connection_is_tested_one_test_at_a_time(
    client: TestClient, db: Db, base: str, added: dict, jobs: RecordedJobs, settings: Settings
) -> None:
    """While a test is under way another is refused. Once a worker finishes it, it is shown, and one can start."""
    url = f"{base}/{added['id']}/tests"
    assert code(client.post(url)) == (409, "already_testing")
    first = db.get(ConnectionTest, uuid.UUID(added["latest_test"]["id"]))
    # What the worker does, through the same functions it uses.
    claimed = tests.claim(db, first.id, first.requested_at + timedelta(seconds=1), settings.patience)
    tests.finish(
        db,
        claimed,
        first.requested_at + timedelta(seconds=2),
        succeeded=True,
        outcome="ok",
        detail="Connected. 9 tables and 1 view can be read.",
        tables=9,
        views=1,
        can_write=True,
        write_reason="The account is a superuser",
        was_encrypted=False,
        server_version="16.4",
        seconds=0.2,
    )
    db.commit()
    shown = client.get(f"{base}/{added['id']}").json()["latest_test"]
    assert (shown["status"], shown["outcome"], shown["tables"], shown["views"]) == ("succeeded", "ok", 9, 1)
    assert (shown["can_write"], shown["write_reason"], shown["was_encrypted"]) == (
        True,
        "The account is a superuser",
        False,
    )
    started = client.post(url)
    assert (started.status_code, started.json()["status"]) == (202, "queued")
    assert [name for name, _ in jobs.sent] == [TEST_CONNECTION, TEST_CONNECTION]
    assert [t["status"] for t in client.get(url).json()["tests"]] == ["queued", "succeeded"]


def test_a_test_no_worker_took_is_shown_as_failed_and_can_be_followed(
    client: TestClient, db: Db, base: str, added: dict
) -> None:
    """Nothing wrote that it failed: it is read so once it has waited too long, and the next test takes its place."""
    stuck = db.get(ConnectionTest, uuid.UUID(added["latest_test"]["id"]))
    stuck.requested_at -= timedelta(seconds=61)
    db.commit()
    shown = client.get(f"{base}/{added['id']}").json()["latest_test"]
    assert (shown["status"], shown["outcome"]) == ("failed", tests.NOT_PICKED_UP)
    assert client.post(f"{base}/{added['id']}/tests").status_code == 202


def test_a_new_name_alone_needs_no_password_and_starts_no_test(
    client: TestClient, db: Db, base: str, added: dict, jobs: RecordedJobs
) -> None:
    """Renaming changes the name and adds one audit entry; the stored password and the tests are as they were."""
    sealed = db.get(Connection, uuid.UUID(added["id"])).sealed_password
    answer = client.patch(f"{base}/{added['id']}", json={"name": "Warehouse (EU)"})
    assert (answer.status_code, answer.json()["name"]) == (200, "Warehouse (EU)")
    assert len(jobs.sent) == 1 and db.get(Connection, uuid.UUID(added["id"])).sealed_password == sealed
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "connection.changed")).one()
    assert entry.details["changed"] == ["name"] and entry.details["password_replaced"] is False
    # Sending what is already there changes nothing and records nothing.
    client.patch(f"{base}/{added['id']}", json={"name": "Warehouse (EU)", "port": 5432})
    assert len(db.scalars(select(AuditEntry).where(AuditEntry.action == "connection.changed")).all()) == 1


@pytest.mark.parametrize(
    "change", [{"host": "93.184.216.99"}, {"port": 6543}, {"account": "admin"}, {"encrypted": False}]
)
def test_changing_where_a_connection_goes_needs_its_password_again(
    client: TestClient, db: Db, base: str, added: dict, jobs: RecordedJobs, change: dict
) -> None:
    """Without the password the change is refused and nothing moves: a stored password is never sent somewhere new."""
    before = client.get(f"{base}/{added['id']}").json()
    assert code(client.patch(f"{base}/{added['id']}", json=change)) == (422, "password_needed")
    db.expire_all()
    assert client.get(f"{base}/{added['id']}").json() == before and len(jobs.sent) == 1


def test_a_change_with_the_password_seals_it_again_and_tests_the_connection(
    client: TestClient, db: Db, base: str, added: dict, jobs: RecordedJobs, settings: Settings
) -> None:
    """A new host with a new password: both are stored, the old password opens nothing, and a test is started."""
    first = db.get(ConnectionTest, uuid.UUID(added["latest_test"]["id"]))
    busy = client.patch(f"{base}/{added['id']}", json={"host": "93.184.216.99", "password": "another-password-7"})
    assert code(busy) == (409, "already_testing"), "a connection is not changed under a test that is running"
    db.expire_all()
    assert db.get(Connection, uuid.UUID(added["id"])).host == "93.184.216.34"
    tests.finish(
        db, tests.claim(db, first.id, first.requested_at, settings.patience), first.requested_at, succeeded=True
    )
    db.commit()

    answer = client.patch(f"{base}/{added['id']}", json={"host": "93.184.216.99", "password": "another-password-7"})
    assert (answer.status_code, answer.json()["host"], answer.json()["latest_test"]["status"]) == (
        200,
        "93.184.216.99",
        "queued",
    )
    assert "another-password-7" not in answer.text
    stored = db.get(Connection, uuid.UUID(added["id"]))
    assert sealing.open_sealed(SEALING_KEYS[1], added["id"], stored.sealed_password) == "another-password-7"
    assert len(jobs.sent) == 2
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "connection.changed")).one()
    assert entry.details["changed"] == ["host"] and entry.details["password_replaced"] is True
    assert "another-password-7" not in str(entry.details)


def test_what_a_change_may_not_do(client: TestClient, base: str, added: dict) -> None:
    """The type cannot be changed, a new address is checked like a first one, and a name in use is refused."""
    url = f"{base}/{added['id']}"
    assert code(client.patch(url, json={"type": "mysql"})) == (422, "invalid_request")
    assert code(client.patch(url, json={"host": "10.9.9.9", "password": DB_PASSWORD})) == (422, "address_not_allowed")
    assert code(client.patch(url, json={"database": " "})) == (422, "invalid_connection")
    client.post(base, json=NEW | {"name": "Archive"})
    assert code(client.patch(url, json={"name": "Archive"})) == (409, "name_taken")
    assert client.get(url).json()["name"] == "Warehouse"


def test_an_editor_deletes_a_connection_and_nothing_of_it_is_left_but_the_audit_entry(
    client: TestClient, db: Db, base: str, added: dict
) -> None:
    """The row, its sealed password and its tests go; the audit log says who deleted what, without the password."""
    assert client.delete(f"{base}/{added['id']}").status_code == 204
    assert client.get(f"{base}/{added['id']}").status_code == 404
    assert db.scalars(select(Connection)).all() == [] and db.scalars(select(ConnectionTest)).all() == []
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "connection.deleted")).one()
    assert (entry.actor, entry.target, entry.details["host"]) == ("editor@example.com", "Warehouse", "93.184.216.34")
    assert client.delete(f"{base}/{added['id']}").status_code == 404
    # The name is free again.
    assert client.post(base, json=NEW).status_code == 201


def test_the_new_settings_come_from_the_environment() -> None:
    """The public key, the allowed hosts, the limits and the queue's address. A key that is not one is refused."""
    read = Settings.from_env(
        {
            "GTF_SECRETS_PUBLIC_KEY": SEALING_KEYS[0],
            "GTF_ALLOWED_DATABASE_HOSTS": "db.internal",
            "GTF_TEST_QUEUED_SECONDS": "30",
            "GTF_QUEUE_URL": "redis://:queue-password@redis:6379/0",
        }
    )
    assert read.secrets_public_key == SEALING_KEYS[0] and read.allowed_hosts.names == {"db.internal"}
    assert read.patience.queued.seconds == 30
    assert "queue-password" not in repr(read)
    assert Settings.from_env({}).secrets_public_key == ""
    for bad in (
        {"GTF_SECRETS_PUBLIC_KEY": "not-a-key"},
        {"GTF_ALLOWED_DATABASE_HOSTS": "a b"},
        {"GTF_TEST_RUNNING_SECONDS": "x"},
    ):
        with pytest.raises(SettingsError, match="GTF_"):
            Settings.from_env(bad)


def test_a_queue_that_is_not_there_refuses_quickly_and_says_nothing_of_its_address(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No queue configured, and one nobody listens on: sending fails as "unavailable", and the log has no password."""
    assert NoJobs().answers() is False
    with pytest.raises(JobsUnavailable, match="GTF_QUEUE_URL is not set"):
        NoJobs().send(TEST_CONNECTION, "id")
    unreachable = CeleryJobs("redis://:queue-password@127.0.0.1:1/0")
    assert unreachable.answers() is False
    with pytest.raises(JobsUnavailable) as raised:
        unreachable.send(TEST_CONNECTION, "id")
    assert "queue-password" not in str(raised.value) and "queue-password" not in caplog.text


LISTED = [
    {"name": "customers", "is_view": False, "columns": 7, "rows": 1200, "rows_exact": False},
    {"name": "orders", "is_view": False, "columns": 6, "rows": 0, "rows_exact": True},
    {"name": "recent_orders", "is_view": True, "columns": 4, "rows": None, "rows_exact": False},
]


@pytest.fixture
def offered(db: Db, added: dict) -> dict:
    """The added connection after a test has read three tables, as the worker would have kept them."""
    scopes.keep_catalogue(db, uuid.UUID(added["id"]), now_utc(), LISTED)
    db.commit()
    return added


def now_utc():  # noqa: ANN201
    from datetime import UTC, datetime

    return datetime.now(UTC)


def test_before_any_test_has_passed_there_is_nothing_to_choose_from(client: TestClient, base: str, added: dict) -> None:
    """No catalogue yet: it reads as empty with no time, the scope is empty, and choosing is refused with why."""
    assert client.get(f"{base}/{added['id']}/catalogue").json() == {"read_at": None, "tables": [], "truncated": False}
    assert client.get(f"{base}/{added['id']}/scope").json() == {"tables": [], "changed_at": None, "missing": []}
    answer = client.put(f"{base}/{added['id']}/scope", json={"tables": ["orders"]})
    assert code(answer) == (409, "nothing_on_offer") and "Test it" in answer.json()["error"]["message"]
    assert added["scope_tables"] == 0


def test_a_member_sees_what_a_connection_offers_and_an_editor_chooses_from_it(
    client: TestClient, db: Db, base: str, offered: dict, sign_in: Callable[[str], None]
) -> None:
    """The catalogue has names and counts, an estimate marked as one; the scope is saved sorted and counted."""
    url = f"{base}/{offered['id']}"
    catalogue = client.get(f"{url}/catalogue").json()
    assert catalogue["tables"] == LISTED and catalogue["read_at"] and catalogue["truncated"] is False

    saved = client.put(f"{url}/scope", json={"tables": ["recent_orders", "customers", "customers"]})
    assert saved.status_code == 200
    assert (saved.json()["tables"], saved.json()["missing"]) == (["customers", "recent_orders"], [])
    assert client.get(url).json()["scope_tables"] == 2
    assert [c["scope_tables"] for c in client.get(base).json()["connections"]] == [2]

    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "connection.scope_set")).one()
    assert (entry.actor, entry.target, entry.details["tables"]) == ("editor@example.com", "Warehouse", 2)
    assert "customers" not in str(entry.details), "the audit log counts the tables; it does not name them"

    sign_in("viewer@example.com")
    assert client.get(f"{url}/scope").json()["tables"] == ["customers", "recent_orders"]
    assert client.get(f"{url}/catalogue").json()["tables"] == LISTED
    # An empty scope is a scope: it clears the choice.
    sign_in("editor@example.com")
    assert client.put(f"{url}/scope", json={"tables": []}).json()["tables"] == []
    assert client.get(url).json()["scope_tables"] == 0


def test_a_scope_may_name_only_what_the_connection_offers(client: TestClient, db: Db, base: str, offered: dict) -> None:
    """A name that is not on offer refuses the whole scope, names what was wrong, and changes nothing."""
    url = f"{base}/{offered['id']}/scope"
    client.put(url, json={"tables": ["orders"]})
    answer = client.put(url, json={"tables": ["orders", "payroll", "secrets"]})
    assert code(answer) == (422, "unknown_tables")
    assert "payroll, secrets" in answer.json()["error"]["message"]
    many = client.put(url, json={"tables": [f"t{i}" for i in range(9)]})
    assert "and 4 more" in many.json()["error"]["message"]
    assert client.get(url).json()["tables"] == ["orders"]
    assert len(db.scalars(select(AuditEntry).where(AuditEntry.action == "connection.scope_set")).all()) == 1
    for body in ({"tables": "orders"}, {"tables": ["orders"], "extra": 1}, {}):
        assert code(client.put(url, json=body)) == (422, "invalid_request")


def test_a_chosen_table_the_database_no_longer_has_is_reported_as_missing(
    client: TestClient, db: Db, base: str, offered: dict
) -> None:
    """The scope keeps the name; reading it says the name is no longer on offer, until the scope is saved again."""
    url = f"{base}/{offered['id']}/scope"
    client.put(url, json={"tables": ["orders", "customers"]})
    scopes.keep_catalogue(db, uuid.UUID(offered["id"]), now_utc(), LISTED[1:])
    db.commit()
    assert client.get(url).json()["missing"] == ["customers"]
    assert code(client.put(url, json={"tables": ["orders", "customers"]})) == (422, "unknown_tables")
    assert client.put(url, json={"tables": ["orders"]}).json()["missing"] == []


def test_pointing_a_connection_elsewhere_forgets_what_the_old_place_offered(
    client: TestClient, db: Db, base: str, offered: dict, settings: Settings
) -> None:
    """A new name keeps the catalogue. A new database drops it, keeps the scope and reports all of it as missing."""
    url = f"{base}/{offered['id']}"
    client.put(f"{url}/scope", json={"tables": ["orders"]})
    first = db.get(ConnectionTest, uuid.UUID(offered["latest_test"]["id"]))
    tests.finish(
        db, tests.claim(db, first.id, first.requested_at, settings.patience), first.requested_at, succeeded=True
    )
    db.commit()

    assert client.patch(url, json={"name": "Warehouse (EU)"}).status_code == 200
    assert len(client.get(f"{url}/catalogue").json()["tables"]) == 3
    assert client.patch(url, json={"database": "other"}).status_code == 200
    assert client.get(f"{url}/catalogue").json() == {"read_at": None, "tables": [], "truncated": False}
    assert client.get(f"{url}/scope").json()["tables"] == ["orders"]
    assert client.get(f"{url}/scope").json()["missing"] == ["orders"]
    assert db.get(Catalogue, uuid.UUID(offered["id"])) is None and db.get(Scope, uuid.UUID(offered["id"])) is not None


def test_deleting_a_connection_removes_what_it_offered_and_what_was_chosen(
    client: TestClient, db: Db, base: str, offered: dict
) -> None:
    """Table names from the customer's database do not outlive the connection."""
    client.put(f"{base}/{offered['id']}/scope", json={"tables": ["orders"]})
    assert client.delete(f"{base}/{offered['id']}").status_code == 204
    assert db.scalars(select(Catalogue)).all() == [] and db.scalars(select(Scope)).all() == []


REPORT = {
    "counts": {"tables": 2, "columns": 13, "declared_joins": 1, "values": 420, "indexed_columns": 5},
    "snapshot": "s-1234567",
    "read_seconds": 1.25,
    "write_seconds": 0.5,
    "join_seconds": 0.25,
    "disk_bytes": 81234,
    "queries": 57,
    "roles": {"category": 4, "identifier": 3},
    "not_indexed": {"its role is not indexed": 8},
    "personal_by_name": 1,
    "personal_by_values": 0,
    "columns_truncated": 2,
    "tables_sampled": ["orders"],
    "tables_without_checksum": ["orders", "recent_orders"],
    "caps_reached": ["the cap of 5,000 queries to the source"],
    "joins_inferred": 3,
    "joins_trusted": 2,
    "joins_by_evidence": {"shared name": 3},
}


@pytest.fixture
def ready(client: TestClient, db: Db, base: str, offered: dict, settings: Settings) -> dict:
    """A connection whose test has passed and whose scope is chosen: one that can be built."""
    first = db.get(ConnectionTest, uuid.UUID(offered["latest_test"]["id"]))
    claimed = tests.claim(db, first.id, first.requested_at, settings.patience)
    tests.finish(db, claimed, first.requested_at, succeeded=True, outcome="ok", detail="Connected.")
    db.commit()
    assert client.put(f"{base}/{offered['id']}/scope", json={"tables": ["orders", "customers"]}).status_code == 200
    return offered


def builder_claims(db: Db, build_id: str) -> GraphBuild:
    """What the builder does first, through the function it uses."""
    build = builds.claim(db, uuid.UUID(build_id), now_utc())
    assert build is not None
    db.commit()
    return build


def test_an_editor_starts_a_build_of_the_scope_and_it_is_sent_to_the_builder(
    client: TestClient, db: Db, base: str, ready: dict, jobs: RecordedJobs
) -> None:
    """Queued with a copy of the scope, handed over by id, written to the audit log, and shown on the connection."""
    url = f"{base}/{ready['id']}"
    started = client.post(f"{url}/builds")
    assert started.status_code == 202, started.text
    build = started.json()
    assert (build["status"], build["scope_tables"], build["stage"], build["report"]) == ("queued", 2, "", None)
    assert jobs.sent[-1] == (BUILD_GRAPH, build["id"])
    assert db.get(GraphBuild, uuid.UUID(build["id"])).scope == ["customers", "orders"]

    shown = client.get(url).json()
    assert shown["graph"] is None and shown["graph_is_of_scope"] is None, "nothing has been built yet"
    assert shown["latest_build"]["id"] == build["id"]
    assert [b["id"] for b in client.get(f"{url}/builds").json()["builds"]] == [build["id"]]
    assert client.get(f"{url}/builds/{build['id']}").json()["status"] == "queued"
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "connection.build_started")).one()
    assert (entry.actor, entry.details["build"], entry.details["tables"]) == ("editor@example.com", build["id"], 2)
    assert code(client.post(f"{url}/builds")) == (409, "already_building")


def test_a_build_is_followed_while_it_runs_and_becomes_the_graph_when_it_succeeds(
    client: TestClient, db: Db, base: str, ready: dict
) -> None:
    """Running: the stage and how far. Succeeded: the report, field by field, and it is the connection's graph."""
    url = f"{base}/{ready['id']}"
    build_id = client.post(f"{url}/builds").json()["id"]
    claimed = builder_claims(db, build_id)
    builds.heard(db, claimed, now_utc(), stage="reading tables", done=1, total=2)
    db.commit()
    running = client.get(f"{url}/builds/{build_id}").json()
    assert (running["status"], running["stage"], running["done"], running["total"]) == (
        "running",
        "reading tables",
        1,
        2,
    )
    assert running["started_at"] and client.get(url).json()["graph"] is None

    builds.finish(db, claimed, now_utc(), "succeeded", snapshot="s-1234567", report=REPORT, stage="")
    db.commit()
    shown = client.get(url).json()
    assert shown["graph"]["id"] == build_id == shown["latest_build"]["id"]
    graph, report = shown["graph"], shown["graph"]["report"]
    assert (graph["status"], graph["snapshot"], graph["stage"]) == ("succeeded", "s-1234567", "")
    assert (report["tables"], report["columns"], report["values"], report["indexed_columns"]) == (2, 13, 420, 5)
    assert (report["joins_inferred"], report["joins_trusted"], report["queries"], report["seconds"]) == (3, 2, 57, 2.0)
    assert report["roles"] == {"category": 4, "identifier": 3} and report["tables_without_checksum"] == 2
    assert report["caps_reached"] == ["the cap of 5,000 queries to the source"]
    assert report["tables_sampled"] == ["orders"]
    assert [c["graph"]["id"] for c in client.get(base).json()["connections"]] == [build_id]

    # The graph was built from the scope as it is. Change the scope, and it no longer is, until it is built again.
    assert shown["graph_is_of_scope"] is True
    client.put(f"{url}/scope", json={"tables": ["orders"]})
    assert client.get(url).json()["graph_is_of_scope"] is False
    client.put(f"{url}/scope", json={"tables": ["customers", "orders"]})
    assert client.get(url).json()["graph_is_of_scope"] is True


def test_a_later_build_that_fails_leaves_the_graph_and_says_why(
    client: TestClient, db: Db, base: str, ready: dict, settings: Settings
) -> None:
    """The graph stays the last build that succeeded; the latest build shows the failure. A silent one reads failed."""
    url = f"{base}/{ready['id']}"
    first = client.post(f"{url}/builds").json()["id"]
    builds.finish(db, builder_claims(db, first), now_utc(), "succeeded", snapshot="s-1", report=REPORT)
    db.commit()
    second = client.post(f"{url}/builds").json()["id"]
    builds.finish(
        db, builder_claims(db, second), now_utc(), "failed", outcome="sign_in_refused", detail="PostgreSQL: refused"
    )
    db.commit()
    shown = client.get(url).json()
    assert shown["graph"]["id"] == first
    assert (shown["latest_build"]["status"], shown["latest_build"]["outcome"]) == ("failed", "sign_in_refused")
    assert shown["latest_build"]["detail"] == "PostgreSQL: refused" and shown["latest_build"]["report"] is None

    third = client.post(f"{url}/builds").json()["id"]
    silent = builder_claims(db, third)
    silent.heard_at -= timedelta(seconds=121)
    silent.claimed_at -= timedelta(seconds=121)
    db.commit()
    shown = client.get(f"{url}/builds/{third}").json()
    assert (shown["status"], shown["outcome"]) == ("failed", builds.BUILDER_STOPPED)
    assert client.post(f"{url}/builds").status_code == 202, "a build that has gone silent does not hold its place"


@pytest.mark.parametrize(
    ("spoil", "expected", "said"),
    [
        ("no scope", "empty_scope", "Choose the tables"),
        ("stale scope", "scope_out_of_date", "1 of the chosen"),
        ("failed test", "not_tested", "did not pass"),
    ],
)
def test_a_build_is_refused_when_there_is_nothing_sound_to_build(
    client: TestClient,
    db: Db,
    base: str,
    ready: dict,
    jobs: RecordedJobs,
    settings: Settings,
    spoil: str,
    expected: str,
    said: str,
) -> None:
    """No scope, a scope naming a table that is gone, or a connection whose latest test failed: refused with why."""
    url = f"{base}/{ready['id']}"
    if spoil == "no scope":
        client.put(f"{url}/scope", json={"tables": []})
    elif spoil == "stale scope":
        scopes.keep_catalogue(db, uuid.UUID(ready["id"]), now_utc(), LISTED[1:])
        db.commit()
    else:
        again = client.post(f"{url}/tests").json()["id"]
        claimed = tests.claim(db, uuid.UUID(again), now_utc(), settings.patience)
        tests.finish(db, claimed, now_utc(), succeeded=False, outcome="no_answer", detail="No answer.")
        db.commit()
    sent = len(jobs.sent)
    answer = client.post(f"{url}/builds")
    assert code(answer) == (409, expected) and said in answer.json()["error"]["message"]
    assert db.scalars(select(GraphBuild)).all() == [] and len(jobs.sent) == sent


def test_a_build_that_cannot_be_sent_is_failed_at_once(
    client: TestClient, db: Db, base: str, ready: dict, jobs: RecordedJobs
) -> None:
    """The queue is down: the answer says so, the build is recorded as failed, and the next one can start."""
    url = f"{base}/{ready['id']}"
    jobs.down = True
    assert code(client.post(f"{url}/builds")) == (503, "queue_unavailable")
    (recorded,) = client.get(f"{url}/builds").json()["builds"]
    assert (recorded["status"], recorded["outcome"]) == ("failed", builds.COULD_NOT_BE_QUEUED)
    jobs.down = False
    assert client.post(f"{url}/builds").status_code == 202


def test_an_editor_cancels_a_queued_build_at_once_and_asks_a_running_one_to_stop(
    client: TestClient, db: Db, base: str, ready: dict
) -> None:
    """Queued: cancelled in the answer. Running: marked for the builder. Either way, once, in the audit log."""
    url = f"{base}/{ready['id']}"
    waiting = client.post(f"{url}/builds").json()["id"]
    stopped = client.post(f"{url}/builds/{waiting}/cancel")
    assert (stopped.status_code, stopped.json()["status"], stopped.json()["outcome"]) == (200, "cancelled", "cancelled")

    working = client.post(f"{url}/builds").json()["id"]
    builder_claims(db, working)
    asked = client.post(f"{url}/builds/{working}/cancel").json()
    assert (asked["status"], asked["cancel_requested"]) == ("running", True)
    # Cancelling what has already been cancelled changes nothing and records nothing more.
    assert client.post(f"{url}/builds/{waiting}/cancel").json()["status"] == "cancelled"
    entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "connection.build_cancelled")).all()
    assert sorted(e.details["build"] for e in entries) == sorted([waiting, working])


def test_a_build_of_another_connection_is_not_found_under_this_one(client: TestClient, base: str, ready: dict) -> None:
    """A build's id under a connection it does not belong to names nothing, to read or to cancel."""
    build_id = client.post(f"{base}/{ready['id']}/builds").json()["id"]
    other = client.post(base, json=NEW | {"name": "Archive"}).json()["id"]
    assert client.get(f"{base}/{other}/builds/{build_id}").status_code == 404
    assert client.get(f"{base}/{other}/builds").json() == {"builds": []}
    assert client.post(f"{base}/{other}/builds/{build_id}/cancel").status_code == 404
    assert client.get(f"{base}/{ready['id']}/builds/not-an-id").status_code == 404
    assert client.get(f"{base}/{ready['id']}/builds/{build_id}").json()["status"] == "queued"


def test_deleting_a_connection_records_its_files_for_removal_and_tells_the_builder(
    client: TestClient, db: Db, base: str, ready: dict, jobs: RecordedJobs
) -> None:
    """Refused while a build is under way. Then the row and its builds go, and a record of the files to remove stays."""
    url = f"{base}/{ready['id']}"
    build_id = client.post(f"{url}/builds").json()["id"]
    answer = client.delete(url)
    assert code(answer) == (409, "build_under_way") and "Cancel the build first" in answer.json()["error"]["message"]
    assert db.get(Connection, uuid.UUID(ready["id"])) is not None and db.scalars(select(StoreRemoval)).all() == []

    builds.finish(db, builder_claims(db, build_id), now_utc(), "succeeded", snapshot="s-1", report=REPORT)
    db.commit()
    assert client.delete(url).status_code == 204
    assert db.scalars(select(GraphBuild)).all() == [] and db.scalars(select(Scope)).all() == []
    assert [r.connection_id for r in db.scalars(select(StoreRemoval))] == [uuid.UUID(ready["id"])]
    assert jobs.sent[-1] == (REMOVE_STORES, ready["id"])


def test_a_connection_is_deleted_even_when_the_builder_cannot_be_told(
    client: TestClient, db: Db, base: str, added: dict, jobs: RecordedJobs
) -> None:
    """The queue is down: the delete still happens, and the record of files to remove waits for the builder."""
    jobs.down = True
    assert client.delete(f"{base}/{added['id']}").status_code == 204
    assert [r.connection_id for r in db.scalars(select(StoreRemoval))] == [uuid.UUID(added["id"])]
