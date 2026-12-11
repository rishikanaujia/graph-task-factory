"""Whether the API and its database answer, and whether connections can be saved and tested.

Needs no session. The status is "ok" when the database answers; the other two
say whether a key for sealing passwords is set and whether the job queue can be
reached, so that whoever runs the installation can see what is missing.
"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from graph_task_factory.server.deps import DbDep, JobsDep, SettingsDep
from graph_task_factory.server.errors import ApiError, ErrorResponse
from graph_task_factory.server.routes.schemas import Health

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health", response_model=Health, responses={503: {"model": ErrorResponse}})
def health(db: DbDep, settings: SettingsDep, jobs: JobsDep) -> Health:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as e:
        raise ApiError(503, "database_unavailable", "The database is not answering.") from e
    return Health(status="ok", sealing_ready=bool(settings.secrets_public_key), queue_ready=jobs.answers())
