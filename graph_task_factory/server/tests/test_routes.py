"""Every route: the normal case, no session, and a workspace the caller is not a member of."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import User
from graph_task_factory.server import access, people
from graph_task_factory.server.access import Role
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import client_address, get_db
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import NOW, ORIGIN

NOT_SIGNED_IN = {"error": {"code": "not_signed_in", "message": "Sign in to continue."}}
NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}


def test_health_needs_no_session(client: TestClient) -> None:
    """Anyone may ask whether the API and its database answer."""
    response = client.get("/api/health")
    assert (response.status_code, response.json()) == (
        200,
        {"status": "ok", "sealing_ready": True, "queue_ready": True},
    )


def test_me_lists_the_callers_workspaces_with_their_role(
    client: TestClient, db: Db, team: dict, sign_in: Callable[[str], None]
) -> None:
    """A person in two workspaces sees both, by name, with the role in each; and no one else's."""
    people.set_member(db, workspace_id=team["other"].id, email="editor@example.com", role=Role.VIEWER, at=NOW)
    db.commit()
    sign_in("editor@example.com")
    body = client.get("/api/me").json()
    assert body["user"] == {"id": str(team["editor"].id), "email": "editor@example.com", "name": "Editor"}
    assert body["workspaces"] == [
        {"id": str(team["workspace"].id), "name": "Analytics", "role": "editor"},
        {"id": str(team["other"].id), "name": "Elsewhere", "role": "viewer"},
    ]
    assert "password" not in str(body) and "hash" not in str(body)


def test_me_without_a_session_is_refused(client: TestClient, team: dict) -> None:
    """No cookie, and a cookie that names no session."""
    assert (client.get("/api/me").status_code, client.get("/api/me").json()) == (401, NOT_SIGNED_IN)
    client.cookies.set("gtf_session", "made-up")
    assert client.get("/api/me").status_code == 401


@pytest.mark.parametrize("who", ["owner", "editor", "viewer"])
def test_a_member_reads_their_workspace(
    client: TestClient, team: dict, sign_in: Callable[[str], None], who: str
) -> None:
    """Each role may read the workspace, and is told its own role."""
    sign_in(f"{who}@example.com")
    response = client.get(f"/api/workspaces/{team['workspace'].id}")
    assert response.status_code == 200
    body = response.json()
    assert (body["id"], body["name"], body["role"]) == (str(team["workspace"].id), "Analytics", who)
    assert set(body) == {"id", "name", "role", "created_at"}


def test_a_workspace_without_a_session_is_refused(client: TestClient, team: dict) -> None:
    """Not signed in: 401, whether or not the workspace exists."""
    assert client.get(f"/api/workspaces/{team['workspace'].id}").json() == NOT_SIGNED_IN
    assert client.get(f"/api/workspaces/{uuid.uuid4()}").status_code == 401


def test_a_workspace_the_caller_is_not_in_cannot_be_told_from_one_that_is_not_there(
    client: TestClient, team: dict, sign_in: Callable[[str], None]
) -> None:
    """Someone else's workspace, an id that names nothing and an id that is not an id: the same answer, to the byte."""
    sign_in("outsider@example.com")
    answers = [
        client.get(f"/api/workspaces/{team['workspace'].id}"),
        client.get(f"/api/workspaces/{uuid.uuid4()}"),
        client.get("/api/workspaces/not-an-id"),
    ]
    assert [a.status_code for a in answers] == [404, 404, 404]
    assert all(a.json() == NOT_FOUND for a in answers) and len({a.content for a in answers}) == 1


def test_the_role_check_orders_the_three_roles(db: Db, team: dict) -> None:
    """A viewer may do what needs a viewer; an editor also what needs an editor; only an owner what needs an owner."""
    workspace = team["workspace"].id
    allowed = {
        (who, needed): _allowed(db, team[who], workspace, needed)
        for who in ("viewer", "editor", "owner")
        for needed in Role
    }
    assert allowed == {
        ("viewer", Role.VIEWER): True, ("viewer", Role.EDITOR): False, ("viewer", Role.OWNER): False,
        ("editor", Role.VIEWER): True, ("editor", Role.EDITOR): True, ("editor", Role.OWNER): False,
        ("owner", Role.VIEWER): True, ("owner", Role.EDITOR): True, ("owner", Role.OWNER): True,
    }  # fmt: skip
    with pytest.raises(ApiError) as refused:
        access.membership(db, team["viewer"], workspace, Role.EDITOR)
    assert (refused.value.status, refused.value.code) == (403, "not_allowed")
    with pytest.raises(ApiError) as hidden:
        access.membership(db, team["outsider"], workspace, Role.VIEWER)
    assert (hidden.value.status, hidden.value.code) == (404, "not_found")


def _allowed(db: Db, user: User, workspace: uuid.UUID, needed: Role) -> bool:
    try:
        access.membership(db, user, workspace, needed)
    except ApiError:
        return False
    return True


def test_an_unknown_address_and_a_wrong_method_use_the_one_error_format(client: TestClient) -> None:
    """Nothing the API answers with is in another shape."""
    assert client.get("/api/nothing-here").json() == NOT_FOUND
    wrong = client.get("/api/auth/sign-in")
    assert (
        wrong.status_code == 405
        and set(wrong.json()) == {"error"}
        and set(wrong.json()["error"]) == {"code", "message"}
    )


def test_an_unexpected_failure_answers_with_a_fixed_sentence(db: Db, settings: Settings) -> None:
    """Whatever went wrong is logged and not returned."""
    app = create_app(settings, session_factory=lambda: db)  # type: ignore[arg-type]

    def broken() -> None:
        raise RuntimeError("the secret detail of what broke")

    app.dependency_overrides[get_db] = broken
    with TestClient(app, raise_server_exceptions=False, headers={"Origin": ORIGIN}) as failing:
        response = failing.get("/api/health")
    assert response.status_code == 500 and "secret detail" not in response.text
    assert response.json() == {"error": {"code": "internal_error", "message": "Something went wrong on our side."}}


def test_the_callers_address_is_taken_from_the_proxy_only_when_one_is_trusted() -> None:
    """With no proxy, a forwarded header is ignored; with one, the entry it added is used, not what the caller wrote."""

    class Request:
        class client:  # noqa: N801
            host = "172.18.0.5"

        headers = {"x-forwarded-for": "6.6.6.6, 203.0.113.7"}

    direct, proxied = Settings(database_url=""), Settings(database_url="", forwarded_hops=1)
    assert client_address(Request(), direct) == "172.18.0.5"  # type: ignore[arg-type]
    assert client_address(Request(), proxied) == "203.0.113.7"  # type: ignore[arg-type]
    Request.headers = {}
    assert client_address(Request(), proxied) == "172.18.0.5"  # type: ignore[arg-type]


def test_no_response_schema_has_a_field_for_a_secret(client: TestClient) -> None:
    """In the generated API description, no response describes a password, a hash or a token."""
    schemas = client.get("/api/openapi.json").json()["components"]["schemas"]
    # What a person sends is named ...Request; everything else is something the API returns.
    responses = {name: s for name, s in schemas.items() if not name.endswith("Request")}
    assert {"ConnectionOut", "ConnectionTestOut", "Account"} <= set(responses)
    fields = {field.lower() for s in responses.values() for field in s.get("properties", {})}
    assert fields and not {f for f in fields if any(word in f for word in ("password", "hash", "token", "secret"))}
