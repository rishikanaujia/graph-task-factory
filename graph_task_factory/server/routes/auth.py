"""Signing in and out."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from graph_task_factory.server import identity
from graph_task_factory.server.deps import AddressDep, DbDep, SettingsDep
from graph_task_factory.server.errors import ErrorResponse
from graph_task_factory.server.routes.schemas import Account, SignedIn, SignInRequest
from graph_task_factory.server.settings import Settings

router = APIRouter(prefix="/api/auth", tags=["identity"])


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
