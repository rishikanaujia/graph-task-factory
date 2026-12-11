"""The API application.

    GTF_DATABASE_URL=... uv run uvicorn --factory graph_task_factory.server.app:create_app

A request that changes something must come from the application's own origin
(`GTF_PUBLIC_ORIGIN`). The frontend talks only to its own origin and forwards
`/api` here, so its requests do; a page on another site cannot make one with a
person's cookie. A request with no Origin header at all is refused too, which
is what a browser never sends for such a request and a script may.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal.db import make_engine, make_session_factory
from graph_task_factory.server import errors, production
from graph_task_factory.server.graphs import GraphReader, make_reader
from graph_task_factory.server.jobs import Jobs, make_jobs
from graph_task_factory.server.limits import BoundedBody
from graph_task_factory.server.routes import (
    audit_log,
    auth,
    connections,
    cost,
    data_checks,
    evaluations,
    graph,
    health,
    invitations,
    members,
    runs,
    task_edits,
    task_sets,
    tasks,
    workspaces,
)
from graph_task_factory.server.routes import settings as settings_routes
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils.logs import keep_queries_out_of_the_access_log
from graph_task_factory.utils.production import DEVELOPMENT_NOTICE, PRODUCTION, UnsafeConfiguration

log = logging.getLogger(__name__)

_READS = frozenset({"GET", "HEAD", "OPTIONS"})


def create_app(
    settings: Settings | None = None,
    session_factory: sessionmaker[Session] | None = None,
    jobs: Jobs | None = None,
    reader: GraphReader | None = None,
) -> FastAPI:
    """The application. With no arguments, settings come from the environment.

    `jobs` and `reader` are replaced in tests.
    """
    from_environment = settings is None
    settings = settings or Settings.from_env(os.environ)
    keep_queries_out_of_the_access_log()
    app = FastAPI(
        title="Graph Task Factory",
        # The API's description, and a page that reads it with scripts from another site, are for
        # development. In production neither is served: the page would run on the application's own origin.
        openapi_url=None if settings.environment == PRODUCTION else "/api/openapi.json",
        docs_url=None if settings.environment == PRODUCTION else "/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.session_factory = session_factory or make_session_factory(make_engine(settings.database_url))
    if settings.environment == PRODUCTION:
        try:
            production.refuse(settings, app.state.session_factory)
        except UnsafeConfiguration as unsafe:
            if not from_environment:
                raise
            # Said plainly and without a traceback: this is the person's to mend, not a fault in the program.
            print(unsafe, file=sys.stderr)
            raise SystemExit(1) from None
    elif from_environment:
        log.warning(DEVELOPMENT_NOTICE)
        if settings.secure_cookies:
            # An address that is not this machine: other people are meant to reach it.
            log.warning(
                "GTF_PUBLIC_ORIGIN is %s, which is not this machine, and GTF_ENVIRONMENT is not production: "
                "nothing about this installation's configuration has been checked.",
                settings.public_origin,
            )
    app.state.jobs = jobs or make_jobs(settings.queue_url)
    app.state.reader = reader or make_reader(settings.reader_url, settings.reader_token)
    errors.install(app)
    app.add_middleware(BoundedBody)

    @app.middleware("http")
    async def _own_origin(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if request.method not in _READS and request.headers.get("origin", "").rstrip("/") != settings.public_origin:
            return JSONResponse(
                status_code=403,
                content={
                    "error": {"code": "wrong_origin", "message": "That request did not come from the application."}
                },
            )
        return await call_next(request)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(workspaces.router)
    app.include_router(connections.router)
    app.include_router(graph.router)
    app.include_router(settings_routes.router)
    app.include_router(cost.router)
    app.include_router(members.router)
    app.include_router(invitations.workspace_router)
    app.include_router(invitations.router)
    app.include_router(audit_log.router)
    app.include_router(runs.workspace_router)
    app.include_router(runs.router)
    app.include_router(tasks.router)
    app.include_router(tasks.connection_router)
    app.include_router(task_edits.router)
    app.include_router(data_checks.router)
    app.include_router(task_sets.router)
    app.include_router(evaluations.router)
    app.include_router(evaluations.version_router)
    return app
