"""Fixtures for the API's tests: the database, an application on it, and people to sign in as."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import User, Workspace
from graph_task_factory.dal.testing import database, db  # noqa: F401
from graph_task_factory.server import people
from graph_task_factory.server.access import Role
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import DOWNLOAD_HEADER, get_db
from graph_task_factory.server.jobs import JobsUnavailable
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils import sealing
from graph_task_factory.utils.addresses import AllowedHosts
from graph_task_factory.utils.package_view import PackageView

ORIGIN = "http://localhost:3000"
PASSWORD = "a long enough password"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
# A pair made for the tests. The API is given the first only; a test opens what it sealed with the second.
SEALING_KEYS = sealing.new_key_pair()


class RecordedJobs:
    """Stands in for the queue: remembers what was sent, or refuses when told the queue is down."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.down = False

    def send(self, name: str, record_id: str) -> None:
        if self.down:
            raise JobsUnavailable("down")
        self.sent.append((name, record_id))

    def answers(self) -> bool:
        return not self.down


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="unused: the tests supply the session",
        secrets_public_key=SEALING_KEYS[0],
        allowed_hosts=AllowedHosts.parse("10.1.0.0/16"),
    )


@pytest.fixture
def jobs() -> RecordedJobs:
    return RecordedJobs()


class StandInReader:
    """Stands in for the reader: remembers what was asked, and answers with what the test set."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str, str, dict]] = []
        # question -> the answer, as the agreed shape or as data for it; or an error to raise.
        self.answers: dict[str, object] = {}

    def ask(self, connection_id, build_id, question, shape, **params):  # noqa: ANN001, ANN201, ANN003
        self.asked.append(
            (str(connection_id), str(build_id), question, {k: v for k, v in params.items() if v is not None})
        )
        answer = self.answers.get(question)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise AssertionError(f"no answer set for {question}")
        return shape.model_validate(answer)

    def package(self, connection_id, run_id, task_id, rows):  # noqa: ANN001, ANN201
        self.asked.append((str(connection_id), str(run_id), "package", {"task": str(task_id), "rows": rows}))
        answer = self.answers.get("package")
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            # By the middle id: a run's for a generated revision, an edit's for an edited one.
            answer = answer(run_id)
            if isinstance(answer, Exception):
                raise answer
        if answer is None:
            raise AssertionError("no answer set for package")
        return PackageView.model_validate(answer)

    def check(self, items):  # noqa: ANN001, ANN201
        self.asked.append(("", "", "check", {"items": [i.model_dump(mode="json", exclude_none=True) for i in items]}))
        answer = self.answers.get("check")
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(items)
        if answer is None:
            raise AssertionError("no answer set for check")
        return answer

    def archive(self, items, strict, manifest=None):  # noqa: ANN001, ANN201
        asked = {"items": [i.model_dump(mode="json", exclude_none=True) for i in items], "strict": strict}
        self.asked.append(("", "", "archive", asked | ({"manifest": manifest} if manifest is not None else {})))
        answer = self.answers.get("archive")
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise AssertionError("no answer set for archive")
        return answer

    def export(self, wanted):  # noqa: ANN001, ANN201
        self.asked.append(("", "", "export", wanted.model_dump(mode="json", exclude_none=True)))
        answer = self.answers.get("export")
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise AssertionError("no answer set for export")
        return answer


@pytest.fixture
def reader() -> StandInReader:
    return StandInReader()


@pytest.fixture
def client(db: Session, settings: Settings, jobs: RecordedJobs, reader: StandInReader) -> Iterator[TestClient]:  # noqa: F811
    """The API on the test's own database session. Requests carry the application's origin, as a browser's would."""
    app = create_app(settings, session_factory=lambda: db, jobs=jobs, reader=reader)  # type: ignore[arg-type]
    app.dependency_overrides[get_db] = lambda: db
    # As the application sends them: its own origin, and the header that marks a download as its own asking.
    with TestClient(app, headers={"Origin": ORIGIN, DOWNLOAD_HEADER: "1"}) as test_client:
        yield test_client


@pytest.fixture
def person(db: Session) -> Callable[..., User]:  # noqa: F811
    """Make an account. Its password is PASSWORD."""

    def make(email: str, name: str = "") -> User:
        user = people.create_user(db, email=email, name=name, password=PASSWORD, min_length=12, at=NOW)
        db.commit()
        return user

    return make


@pytest.fixture
def team(db: Session, person: Callable[..., User]) -> dict[str, object]:  # noqa: F811
    """A workspace with an owner, an editor and a viewer, and a person who is in another workspace only."""
    owner, editor, viewer, outsider = (
        person(f"{n}@example.com", n.title()) for n in ("owner", "editor", "viewer", "outsider")
    )
    workspace = people.create_workspace(db, name="Analytics", owner_email=owner.email, at=NOW)
    people.set_member(db, workspace_id=workspace.id, email=editor.email, role=Role.EDITOR, at=NOW)
    people.set_member(db, workspace_id=workspace.id, email=viewer.email, role=Role.VIEWER, at=NOW)
    other = people.create_workspace(db, name="Elsewhere", owner_email=outsider.email, at=NOW)
    db.commit()
    return {
        "workspace": workspace,
        "other": other,
        "owner": owner,
        "editor": editor,
        "viewer": viewer,
        "outsider": outsider,
    }


@pytest.fixture
def sign_in(client: TestClient) -> Callable[[str], None]:
    """Sign the test client in as a person."""

    def do(email: str) -> None:
        response = client.post("/api/auth/sign-in", json={"email": email, "password": PASSWORD})
        assert response.status_code == 200, response.text

    return do


__all__ = ["NOW", "ORIGIN", "PASSWORD", "Workspace"]
