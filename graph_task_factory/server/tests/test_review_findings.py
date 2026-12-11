"""What the security review found in who may do what, each held by a test that fails without its fix
(docs/SECURITY_REVIEW.md)."""

# Fixtures of other tests are imported and then named as arguments.
# ruff: noqa: F811

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session as Db
from sqlalchemy.orm import sessionmaker

from graph_task_factory.dal.models import AuditEntry, Invitation, SignInAttempt
from graph_task_factory.dal.testing import database  # noqa: F401
from graph_task_factory.server import identity, people
from graph_task_factory.server.access import Role
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import DOWNLOAD_HEADER
from graph_task_factory.server.errors import path_number
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import NOW, ORIGIN, RecordedJobs, StandInReader
from graph_task_factory.server.tests.test_every_route import held  # noqa: F401


def test_attempts_for_one_address_take_turns_so_that_requests_sent_together_are_counted(database: Engine) -> None:
    """Two requests for one email address, on two connections. While the first has not finished, the second
    is told so at once: it does not read the count, and it does not wait, which held a connection to the
    database while it did. For another address it goes ahead. Once the first is done, the next goes ahead."""
    sessions = sessionmaker(bind=database)
    with sessions() as first, sessions() as second:
        assert identity.one_at_a_time(first, "email ada@example.com", "address 203.0.113.7")
        assert identity.one_at_a_time(second, "email someone.else@example.com", "address 198.51.100.9")
        assert not identity.one_at_a_time(second, "email ada@example.com")
        second.rollback()
        assert not identity.one_at_a_time(second, "address 203.0.113.7")
        second.rollback()
        first.rollback()
        assert identity.one_at_a_time(second, "email ada@example.com", "address 203.0.113.7")
        second.rollback()


def test_an_ipv6_caller_is_counted_by_their_network_and_an_ipv4_one_by_their_address() -> None:
    """A /64 is one caller's: counted address by address, it is more addresses than any limit counts."""
    assert (
        identity.counted_as("2001:db8:1:2:aaaa::1")
        == identity.counted_as("2001:db8:1:2:bbbb::9")
        == "2001:db8:1:2::/64"
    )
    assert identity.counted_as("2001:db8:1:3::1") != identity.counted_as("2001:db8:1:2::1")
    assert identity.counted_as("::ffff:203.0.113.7") == identity.counted_as("203.0.113.7") == "203.0.113.7"
    assert identity.counted_as("testclient") == "testclient"


def test_passwords_are_checked_a_few_at_a_time_and_one_that_waits_too_long_is_told_to_try_again(
    db: Db, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each check of a password takes tens of megabytes. With every turn taken, an attempt waits a moment
    and is then refused, having asked nothing of the database."""
    monkeypatch.setattr(identity, "WAIT_FOR_A_CHECK_SECONDS", 0.05)
    taken = [identity._checking.acquire(timeout=1) for _ in range(identity.CHECKS_AT_ONCE)]
    try:
        assert all(taken)
        with pytest.raises(identity.ApiError, match="Another attempt is being checked"):
            identity.sign_in(db, settings, "ada@example.com", "a wrong password, here", "10.0.0.1", "")
    finally:
        for _ in taken:
            identity._checking.release()
    assert db.query(SignInAttempt).count() == 0


def test_an_invitation_does_not_outlive_the_owner_who_made_it(
    client: TestClient, sign_in: Callable, db: Db, team: dict, person: Callable
) -> None:
    """An owner invites two addresses of their own choosing, as an owner and as a viewer. Made an editor, or
    removed, their open invitations are withdrawn, each with its entry; the links no longer work. Another
    owner's invitations, and ones already used, are left alone."""
    workspace = team["workspace"]
    second = person("second@example.com", "Second")
    people.set_member(db, workspace_id=workspace.id, email=second.email, role=Role.OWNER, at=NOW)
    db.commit()
    address = f"/api/workspaces/{workspace.id}/invitations"

    def invited(email: str, role: str) -> str:
        made = client.post(address, json={"email": email, "role": role})
        assert made.status_code == 201, made.text
        return made.json()["link"].split("#", 1)[1]

    sign_in("second@example.com")
    kept_for_later = invited("mine@elsewhere.example", "owner")
    another = invited("colleague@example.com", "viewer")
    sign_in("owner@example.com")
    by_the_other_owner = invited("guest@example.com", "viewer")

    def usable(token: str) -> bool:
        return client.post("/api/invitations/look", json={"token": token}).status_code == 200

    assert usable(kept_for_later) and usable(another) and usable(by_the_other_owner)
    people.set_member(db, workspace_id=workspace.id, email=second.email, role=Role.EDITOR, at=NOW)
    db.commit()
    assert not usable(kept_for_later) and not usable(another)
    assert usable(by_the_other_owner)
    withdrawn = db.scalars(select(AuditEntry).where(AuditEntry.action == "invitation.withdrawn")).all()
    assert sorted(e.target for e in withdrawn) == ["colleague@example.com", "mine@elsewhere.example"]
    assert {e.details["because"] for e in withdrawn} == {"the person who made it is no longer an owner"}

    # And when a person is removed: what they made while an owner again goes with them.
    people.set_member(db, workspace_id=workspace.id, email=second.email, role=Role.OWNER, at=NOW)
    db.commit()
    sign_in("second@example.com")
    again = invited("mine@elsewhere.example", "owner")
    people.remove_member(db, workspace_id=workspace.id, email=second.email, at=NOW)
    db.commit()
    assert not usable(again) and usable(by_the_other_owner)
    assert db.scalars(select(Invitation).where(Invitation.withdrawn_at.is_(None))).one().email == "guest@example.com"


def test_a_download_is_given_only_when_the_application_asked_for_it(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    held,  # noqa: ANN001
) -> None:
    """A link on another site makes a signed-in person's browser ask for a download, with their cookie and
    without the application's header. Each of the five downloads is refused, and no entry is written in
    their name."""
    sign_in("viewer@example.com")
    ids, base = held.ids, f"/api/workspaces/{held.ids['workspace_id']}"
    downloads = [
        f"{base}/tasks/{ids['task_id']}/download",
        f"{base}/connections/{ids['connection_id']}/tasks/download",
        f"{base}/task-sets/{ids['set_id']}/versions/1/download",
        f"{base}/task-sets/{ids['set_id']}/versions/1/export",
        f"{base}/evaluations/{ids['evaluation_id']}/download",
    ]
    entries = db.query(AuditEntry).count()
    for url in downloads:
        refused = client.get(url, headers={DOWNLOAD_HEADER: ""})
        assert (refused.status_code, refused.json()["error"]["code"]) == (403, "not_from_the_application"), url
    assert db.query(AuditEntry).count() == entries


def test_a_number_in_a_path_is_ascii_digits_and_anything_else_names_nothing(
    client: TestClient,
    sign_in: Callable,
    held,  # noqa: ANN001
) -> None:
    """A character that is a digit to Python and not to `int` ("²") answered with a failure of the server. It
    is not a number: not found, like any other text."""
    assert [path_number(t) for t in ("1", "007", "0", "²", "１", "-1", "1e3", "", "123456789")] == [
        1,
        7,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    ]
    assert path_number("0", least=0) == 0
    sign_in("viewer@example.com")
    ids, base = held.ids, f"/api/workspaces/{held.ids['workspace_id']}"
    for url in (
        f"{base}/task-sets/{ids['set_id']}/versions/²",
        f"{base}/task-sets/{ids['set_id']}/versions/²/evaluation-form",
        f"{base}/evaluations/{ids['evaluation_id']}/tasks/²",
        f"{base}/tasks/{ids['task_id']}/revisions/²",
    ):
        assert client.get(url).status_code == 404, url


def test_a_list_is_never_narrowed_by_another_workspaces_set(
    client: TestClient,
    sign_in: Callable,
    held,  # noqa: ANN001
) -> None:
    """Evaluations asked for by a set of another workspace and by a set nobody has: the same empty list, and
    the other workspace's set is not looked into."""
    sign_in("outsider@example.com")
    base = f"/api/workspaces/{held.other.id}/evaluations"
    theirs = client.get(f"{base}?task_set={held.ids['set_id']}&version=1")
    nobodys = client.get(f"{base}?task_set={uuid.uuid4()}&version=1")
    assert theirs.status_code == nobodys.status_code == 200
    assert theirs.json() == nobodys.json() == {"evaluations": []}


def test_the_apis_description_and_its_page_are_not_served_in_production(
    db: Db, settings: Settings, jobs: RecordedJobs, reader: StandInReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In development both are there. In production neither is: the page would run scripts from another site
    on the application's own origin."""
    from graph_task_factory.server import production

    monkeypatch.setattr(production, "refuse", lambda _settings, _sessions: None)
    given = {"session_factory": lambda: db, "jobs": jobs, "reader": reader}
    with TestClient(create_app(settings, **given), headers={"Origin": ORIGIN}) as development:  # type: ignore[arg-type]
        assert [development.get(p).status_code for p in ("/api/openapi.json", "/api/docs")] == [200, 200]
    live = dataclasses.replace(settings, environment="production")
    with TestClient(create_app(live, **given), headers={"Origin": ORIGIN}) as in_production:  # type: ignore[arg-type]
        assert [in_production.get(p).status_code for p in ("/api/openapi.json", "/api/docs")] == [404, 404]
        assert in_production.get("/api/health").status_code == 200


def test_a_column_a_person_has_just_marked_off_limits_gives_no_values_before_the_graph_is_built_again(
    client: TestClient,
    sign_in: Callable,
    db: Db,
    held,
    reader: StandInReader,  # noqa: ANN001
) -> None:
    """The graph still holds the values of a column a person has excluded or marked as personal data, until
    it is built again. From the decision on, the application gives none: a page of its values is refused,
    and a search leaves it out. A column nobody decided about is given as before."""
    from graph_task_factory.dal import decisions
    from graph_task_factory.server.tests.test_task_sets import at

    base = f"/api/workspaces/{held.ids['workspace_id']}/connections/{held.ids['connection_id']}/graph"
    home = {"stored": "Ann", "rows": 1, "role": "name"}
    reader.answers["values"] = {"table": "t", "column": "c", "values": [], "total": 0, "offset": 0}
    reader.answers["search"] = {
        "query": "ann",
        "exact": [{"table": "staff", "column": "nickname", **home}, {"table": "staff", "column": "city", **home}],
        "similar": [
            {"value": "anna", "homes": [{"table": "staff", "column": "nickname", **home}]},
            {"value": "annecy", "homes": [{"table": "staff", "column": "city", **home}]},
        ],
    }
    sign_in("viewer@example.com")
    before = client.get(f"{base}/search?q=ann").json()["result"]
    assert len(before["exact"]) == 2 and len(before["similar"]) == 2
    assert client.get(f"{base}/values?table=staff&column=nickname").status_code == 200

    decisions.decide_column(db, held.ids["connection_id"], ("staff", "nickname"), "marked", None, at())
    db.commit()
    refused = client.get(f"{base}/values?table=staff&column=nickname")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "column_off_limits")
    after = client.get(f"{base}/search?q=ann").json()["result"]
    assert [h["column"] for h in after["exact"]] == ["city"]
    assert [h["value"] for h in after["similar"]] == ["annecy"]
    assert client.get(f"{base}/values?table=staff&column=city").status_code != 409
    asked = [q for _, _, q, params in reader.asked if q == "values" and params.get("column") == "nickname"]
    assert len(asked) <= 1, "once a column is off limits the reader is not asked for its values"


def test_a_request_larger_than_the_api_reads_is_refused_before_it_is_read(client: TestClient) -> None:
    """Said to be larger, refused at once; sent in pieces without saying, refused once past the bound. Neither
    reaches the route: the sign-in is not attempted. An ordinary request is unaffected."""
    from graph_task_factory.server.limits import MAX_REQUEST_BYTES

    big = b'{"email": "a@b.co", "password": "' + b"x" * (MAX_REQUEST_BYTES + 10) + b'"}'
    said = client.post("/api/auth/sign-in", content=big, headers={"content-type": "application/json"})
    assert (said.status_code, said.json()["error"]["code"]) == (413, "request_too_large")

    def pieces():  # noqa: ANN202
        yield b'{"email": "a@b.co", "password": "'
        for _ in range(MAX_REQUEST_BYTES // 65536 + 2):
            yield b"x" * 65536
        yield b'"}'

    unsaid = client.post("/api/auth/sign-in", content=pieces(), headers={"content-type": "application/json"})
    assert (unsaid.status_code, unsaid.json()["error"]["code"]) == (413, "request_too_large")
    ordinary = client.post("/api/auth/sign-in", json={"email": "nobody@example.com", "password": "not it at all"})
    assert ordinary.status_code == 401


def test_two_revisions_differing_throughout_are_compared_at_once() -> None:
    """Eighteen hundred lines each, every one different: line by line, as before, and in milliseconds where the
    old comparison took hours."""
    import time

    from graph_task_factory.server.task_edits import lines

    a = "\n".join(f"-- c{n:05d}" for n in range(1800))
    b = "\n".join(f"-- d{n:05d}" for n in range(1800))
    began = time.perf_counter()
    found = lines(a, b)
    assert time.perf_counter() - began < 1
    assert len(found) == 3600 and {line.side for line in found} == {"a", "b"}
    assert [(line.side, line.text) for line in lines("SELECT 1\nFROM t\nWHERE x", "SELECT 1\nFROM u\nWHERE x")] == [
        ("both", "SELECT 1"),
        ("a", "FROM t"),
        ("b", "FROM u"),
        ("both", "WHERE x"),
    ]


def test_a_workspace_may_have_fifty_connections_and_no_more(
    client: TestClient, sign_in: Callable, db: Db, team: dict, settings: Settings
) -> None:
    """Every connection's builds, tests and runs share the installation's workers. Past the bound, adding one
    is refused, saying why; another workspace is not counted with this one."""
    from graph_task_factory.server.tests.test_task_sets import a_connection

    workspace = team["workspace"]
    for n in range(settings.max_connections_per_workspace - 1):
        a_connection(db, workspace.id, f"C{n}")
    sign_in("editor@example.com")
    body = {"name": "Last", "type": "postgresql", "host": "93.184.216.34", "port": 5432, "database": "shop"}
    body |= {"account": "reader", "password": "a password for a database"}
    url = f"/api/workspaces/{workspace.id}/connections"
    assert client.post(url, json=body).status_code == 201
    refused = client.post(url, json=body | {"name": "One too many"})
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "too_many_connections")
    assert "is the most it may have" in refused.json()["error"]["message"]
    assert settings.max_connections_per_workspace == 50
