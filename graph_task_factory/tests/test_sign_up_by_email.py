"""Signing up and resetting a password, from the API to the worker and back (docs/product/R16.md).

The API and the worker are each tested apart; here the API's request is taken
up by the worker's job, the token is read from the mail the worker would have
sent, and the API is given it, as a person's browser would. No mail server is
reached: a sender that keeps what it is given stands in for one.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal.testing import database, db, session_factory  # noqa: F401
from graph_task_factory.server.app import create_app
from graph_task_factory.server.deps import get_db
from graph_task_factory.server.settings import Settings
from graph_task_factory.server.tests.conftest import ORIGIN, SEALING_KEYS, RecordedJobs
from graph_task_factory.utils.jobs import SEND_EMAIL_LINK
from graph_task_factory.workers.email_links import send_link
from graph_task_factory.workers.mail import MailSettings

PASSWORD = "a long enough password for this"
MAIL = MailSettings(
    on=True, host="smtp.example.com", user="u", password="p" * 20, sender="no-reply@example.com", public_origin=ORIGIN
)
COMPOSE = Path(__file__).resolve().parents[2] / "deploy" / "docker-compose.yml"


@pytest.fixture
def client(db: Session) -> Iterator[tuple[TestClient, RecordedJobs]]:  # noqa: F811
    settings = Settings(database_url="unused", secrets_public_key=SEALING_KEYS[0], sign_up=True, email_links=True)
    jobs = RecordedJobs()
    app = create_app(settings, session_factory=lambda: db, jobs=jobs)  # type: ignore[arg-type]
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app, headers={"Origin": ORIGIN}) as test_client:
        yield test_client, jobs


def mailed(jobs: RecordedJobs, factory: sessionmaker[Session]) -> list[EmailMessage]:
    """Carry out every job the API sent, as the worker would, and give back what it mailed."""
    kept: list[EmailMessage] = []
    for name, record_id in jobs.sent:
        assert name == SEND_EMAIL_LINK
        send_link(factory, uuid.UUID(record_id), MAIL, lambda _settings, message: kept.append(message))
    jobs.sent.clear()
    return kept


def token_in(message: EmailMessage) -> str:
    found = re.search(rf"{re.escape(ORIGIN)}/email-link#(\S+)", message.get_content())
    assert found, message.get_content()
    return found.group(1)


def test_a_person_signs_up_forgets_their_password_and_chooses_another(
    client: tuple[TestClient, RecordedJobs],
    session_factory: sessionmaker[Session],  # noqa: F811
) -> None:
    """Sign up, open the link, choose a password, be signed in with a workspace; sign out; forget it, open the
    reset link, choose another, and sign in with that one only."""
    api, jobs = client
    assert api.post("/api/auth/sign-up", json={"email": "nia@example.com", "name": "Nia"}).status_code == 202
    (welcome,) = mailed(jobs, session_factory)
    used = api.post("/api/auth/link/use", json={"token": token_in(welcome), "password": PASSWORD})
    assert used.status_code == 200, used.text
    assert [w["name"] for w in api.get("/api/me").json()["workspaces"]] == ["Nia's workspace"]

    api.post("/api/auth/sign-out")
    assert api.post("/api/auth/forgot", json={"email": "nia@example.com"}).status_code == 202
    (reset,) = mailed(jobs, session_factory)
    new = "another long enough password"
    assert api.post("/api/auth/link/use", json={"token": token_in(reset), "password": new}).status_code == 200
    assert api.post("/api/auth/sign-in", json={"email": "nia@example.com", "password": PASSWORD}).status_code == 401
    assert api.post("/api/auth/sign-in", json={"email": "nia@example.com", "password": new}).status_code == 200


def test_only_the_short_jobs_worker_is_given_the_mail_servers_password() -> None:
    """In the Compose file the mail server's password is set once, under the worker, and under no other
    service: not the API, the builder, the runner or the reader (docs/product/R16.md)."""
    lines = COMPOSE.read_text().splitlines()
    held = [n for n, line in enumerate(lines) if "GTF_SMTP_PASSWORD" in line and not line.lstrip().startswith("#")]
    assert len(held) == 1
    services = [
        (n, line.strip().rstrip(":"))
        for n, line in enumerate(lines)
        if re.fullmatch(r"  [a-z][a-z-]*:", line) and n > lines.index("services:")
    ]
    under = max((n, name) for n, name in services if n < held[0])[1]
    assert under == "worker"
