"""What a route is given: a database session, the settings, the caller's address, the signed-in person."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal.models import User
from graph_task_factory.server import identity
from graph_task_factory.server.errors import ApiError, not_signed_in
from graph_task_factory.server.graphs import GraphReader
from graph_task_factory.server.jobs import Jobs
from graph_task_factory.server.settings import Settings


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_jobs(request: Request) -> Jobs:
    return request.app.state.jobs


def get_reader(request: Request) -> GraphReader:
    return request.app.state.reader


def get_db(request: Request) -> Iterator[Db]:
    """A session for one request. Routes commit what they change; anything left is rolled back."""
    with request.app.state.session_factory() as session:
        yield session


def client_address(request: Request, settings: Annotated[Settings, Depends(get_settings)]) -> str:
    """The address a request came from, for counting failed sign-ins.

    Behind proxies, each adds the address it heard from to X-Forwarded-For; the
    entry added by the outermost proxy we trust is the caller's. Entries before
    it were sent by the caller and can say anything.
    """
    peer = request.client.host if request.client else ""
    if settings.forwarded_hops:
        entries = [e.strip() for e in request.headers.get("x-forwarded-for", "").split(",") if e.strip()]
        if len(entries) >= settings.forwarded_hops:
            return entries[-settings.forwarded_hops]
    return peer


def current_user(
    request: Request,
    db: Annotated[Db, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    user = identity.session_user(db, settings, request.cookies.get(identity.COOKIE))
    if user is None:
        raise not_signed_in()
    return user


DbDep = Annotated[Db, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
AddressDep = Annotated[str, Depends(client_address)]
UserDep = Annotated[User, Depends(current_user)]
JobsDep = Annotated[Jobs, Depends(get_jobs)]
ReaderDep = Annotated[GraphReader, Depends(get_reader)]


# A download is a GET, so the check of where a changing request came from does not see it, and a
# browser sends the session's cookie when another site links to it. Yet every download writes an
# audit entry in the person's name. The application sends this header with each; a link cannot.
DOWNLOAD_HEADER = "x-gtf-download"


def asked_for_by_the_application(request: Request) -> None:
    """Refuse a download that the application itself did not ask for."""
    if not request.headers.get(DOWNLOAD_HEADER):
        raise ApiError(403, "not_from_the_application", "That request did not come from the application.")


FromApplication = Depends(asked_for_by_the_application)
