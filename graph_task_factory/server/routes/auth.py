"""Signing in and out; the demo; signing up and resetting a password by a link sent by email.

Every route here is reached without a session. Those that look at a token or
start a session count what they are asked against the caller's address, and
answer alike whatever the address or the token (docs/product/R15.md, R16.md).
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from graph_task_factory.server import demo, email_links, identity
from graph_task_factory.server.deps import AddressDep, DbDep, JobsDep, SettingsDep
from graph_task_factory.server.errors import ErrorResponse
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import (
    Account,
    ForgotRequest,
    LinkAsked,
    LinkFor,
    LinkLookRequest,
    LinkUsed,
    LinkUseRequest,
    SignedIn,
    SignInOptions,
    SignInRequest,
    SignUpRequest,
)
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils.email_links import RESET, SIGN_UP

router = APIRouter(prefix="/api/auth", tags=["identity"])

_OPEN = {
    404: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    429: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}


def keep_session(response: Response, settings: Settings, done: identity.SignedIn) -> None:
    """Give the browser its session, in a cookie no script can read."""
    response.set_cookie(
        identity.COOKIE,
        done.token,
        max_age=int(settings.session_lifetime.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
        path="/",
    )


@router.post(
    "/sign-in",
    response_model=SignedIn,
    responses={401: {"model": ErrorResponse}, 429: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def sign_in(
    body: SignInRequest, request: Request, response: Response, db: DbDep, settings: SettingsDep, address: AddressDep
) -> SignedIn:
    """Check an email address and password, and start a session held in a cookie."""
    done = identity.sign_in(db, settings, body.email, body.password, address, request.headers.get("user-agent", ""))
    keep_session(response, settings, done)
    return SignedIn(user=Account.of(done.user))


@router.post("/sign-out", status_code=204)
def sign_out(request: Request, response: Response, db: DbDep) -> None:
    """End the session, if there is one. Signing out twice is not an error."""
    identity.sign_out(db, request.cookies.get(identity.COOKIE))
    response.delete_cookie(identity.COOKIE, path="/")


@router.get("/options", response_model=SignInOptions)
def options(db: DbDep, settings: SettingsDep) -> SignInOptions:
    """What the sign-in page offers here: the demo, signing up, resetting a password."""
    return SignInOptions(
        demo=demo.ready(db, settings) is not None,
        sign_up=settings.sign_up and settings.email_links,
        reset=settings.email_links,
    )


@router.post("/demo", response_model=SignedIn, responses=_OPEN)
def try_the_demo(
    request: Request, response: Response, db: DbDep, settings: SettingsDep, address: AddressDep
) -> SignedIn:
    """Start a session as the demo account. No password is asked for or given."""
    done = demo.sign_in(db, settings, address, request.headers.get("user-agent", ""), now())
    keep_session(response, settings, done)
    return SignedIn(user=Account.of(done.user))


@router.post("/sign-up", response_model=LinkAsked, status_code=202, responses=_OPEN)
def sign_up(body: SignUpRequest, db: DbDep, settings: SettingsDep, jobs: JobsDep, address: AddressDep) -> LinkAsked:
    """Ask for a link to sign up with. The answer is the same whether or not the address has an account."""
    return LinkAsked(message=email_links.ask(db, settings, jobs, SIGN_UP, body.email, body.name, address, now()))


@router.post("/forgot", response_model=LinkAsked, status_code=202, responses=_OPEN)
def forgot(body: ForgotRequest, db: DbDep, settings: SettingsDep, jobs: JobsDep, address: AddressDep) -> LinkAsked:
    """Ask for a link to choose a new password with. The answer is the same whether or not there is an account."""
    return LinkAsked(message=email_links.ask(db, settings, jobs, RESET, body.email, "", address, now()))


@router.post("/link/look", response_model=LinkFor, responses=_OPEN)
def look_at_link(body: LinkLookRequest, db: DbDep, settings: SettingsDep, address: AddressDep) -> LinkFor:
    """What a link is for. Changes nothing."""
    found = email_links.find(db, settings, body.token, address, now())
    return LinkFor(kind=found.kind, email=found.email, expires_at=found.expires_at)


@router.post("/link/use", response_model=LinkUsed, responses=_OPEN)
def use_link(
    body: LinkUseRequest, request: Request, response: Response, db: DbDep, settings: SettingsDep, address: AddressDep
) -> LinkUsed:
    """Choose a password by a link: make the account and its workspace, or set a new password and end every
    session. The person is then signed in."""
    at = now()
    found = email_links.find(db, settings, body.token, address, at)
    used = email_links.use(db, settings, found, body.password, at)
    done = identity.start_session(db, settings, used.user, address, request.headers.get("user-agent", ""), at)
    db.commit()
    keep_session(response, settings, done)
    return LinkUsed(user=Account.of(used.user), workspace_id=used.workspace.id if used.workspace else None)
