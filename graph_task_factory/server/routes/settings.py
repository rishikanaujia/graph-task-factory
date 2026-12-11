"""A workspace's settings. So far: how personal data is recognised and handled (APP-9, APP-10).

Every member may read them; only an owner may change them. A change takes
effect at each connection's next build, so the answer says, for each
connection, what its graph marked and whether it was built with the settings
as they now are.
"""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter
from sqlalchemy import select

from graph_task_factory.dal import builds, workspace_settings
from graph_task_factory.dal.models import Connection
from graph_task_factory.server import access, audit, model_settings
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, JobsDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ApiError, ErrorResponse, not_found
from graph_task_factory.server.identity import now
from graph_task_factory.server.jobs import JobsUnavailable
from graph_task_factory.server.routes.schemas import (
    ModelOfferOut,
    ModelSettingsOut,
    ModelSettingsRequest,
    PersonalDataConnection,
    PersonalDataOut,
    PersonalDataRequest,
    RunDefaults,
    RunDefaultsOut,
    RunRoleOut,
)
from graph_task_factory.utils.jobs import REFRESH_MODELS
from graph_task_factory.utils.personal_data import DEFAULT_NAME_WORDS, PersonalDataSettings

router = APIRouter(prefix="/api/workspaces/{workspace_id}/settings", tags=["settings"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
# A word that marks a column is matched against the words of a column's name, which are letters and digits.
_WORD = re.compile(r"[a-z0-9]{2,40}")
# The most words a workspace may list. A guess: the default list has thirteen.
MAX_WORDS = 100


def _workspace(db: DbDep, user: UserDep, workspace_id: str, needed: Role) -> uuid.UUID:
    try:
        wanted = uuid.UUID(workspace_id)
    except ValueError:
        raise not_found() from None
    access.membership(db, user, wanted, needed)
    return wanted


def _words(given: list[str]) -> tuple[str, ...]:
    """The words as they are kept: trimmed, lower-case, each once, in the order given."""
    kept: list[str] = []
    for word in (w.strip().lower() for w in given):
        if not word:
            continue
        if not _WORD.fullmatch(word):
            raise ApiError(
                422,
                "invalid_settings",
                f"{word!r} cannot be used: a word is 2 to 40 letters and digits, with no spaces or punctuation.",
            )
        if word not in kept:
            kept.append(word)
    if len(kept) > MAX_WORDS:
        raise ApiError(422, "invalid_settings", f"At most {MAX_WORDS} words can be listed.")
    return tuple(kept)


def _out(db: DbDep, workspace: uuid.UUID) -> PersonalDataOut:
    chosen = workspace_settings.personal_data(db, workspace)
    found = db.scalars(
        select(Connection).where(Connection.workspace_id == workspace).order_by(Connection.name, Connection.id)
    ).all()
    graphs = builds.current(db, [c.id for c in found])
    connections = []
    for c in found:
        report = graphs[c.id].report or {} if c.id in graphs else None
        connections.append(
            PersonalDataConnection(
                id=c.id,
                name=c.name,
                has_graph=report is not None,
                # From the graph's own build: counted there, not here. None where there is no graph to count in.
                by_name=int(report.get("personal_by_name", 0)) if report is not None else None,
                by_values=int(report.get("personal_by_values", 0)) if report is not None else None,
                by_person=int(report.get("personal_by_person", 0)) if report is not None else None,
                built_with_these=report.get("personal_data_settings") == chosen.as_data()
                if report is not None
                else None,
            )
        )
    return PersonalDataOut(
        detect=chosen.detect,
        name_words=list(chosen.name_words),
        by_values=chosen.by_values,
        hide_names=chosen.hide_names,
        join_keys=chosen.join_keys,
        default_name_words=list(DEFAULT_NAME_WORDS),
        connections=connections,
    )


@router.get("/personal-data", response_model=PersonalDataOut, responses=_READ)
def read_personal_data(workspace_id: str, db: DbDep, user: UserDep) -> PersonalDataOut:
    """How the workspace has personal data recognised, and what each connection's graph marked."""
    return _out(db, _workspace(db, user, workspace_id, Role.VIEWER))


@router.put(
    "/personal-data",
    response_model=PersonalDataOut,
    responses=_READ | {403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def set_personal_data(workspace_id: str, body: PersonalDataRequest, db: DbDep, user: UserDep) -> PersonalDataOut:
    """Change how personal data is recognised. Only an owner may. It takes effect at each connection's next build."""
    workspace = _workspace(db, user, workspace_id, Role.OWNER)
    before = workspace_settings.personal_data(db, workspace)
    chosen = PersonalDataSettings(
        detect=body.detect,
        name_words=_words(body.name_words),
        by_values=body.by_values,
        hide_names=body.hide_names,
        join_keys=body.join_keys,
    )
    changed = sorted(k for k, v in chosen.as_data().items() if before.as_data()[k] != v)
    if changed:
        at = now()
        workspace_settings.set_personal_data(db, workspace, chosen, user.id, at)
        audit.record(
            db,
            at=at,
            actor=user,
            action="workspace.personal_data_settings_changed",
            workspace_id=workspace,
            target="personal data",
            # Which settings changed, and what detection and the two permissions now are. Not the list of words.
            details={
                "changed": changed,
                "detect": chosen.detect,
                "by_values": chosen.by_values,
                "hide_names": chosen.hide_names,
                "join_keys": chosen.join_keys,
                "words": len(chosen.name_words),
            },
        )
        db.commit()
    return _out(db, workspace)


def _models_out(db: DbDep, workspace: uuid.UUID) -> ModelSettingsOut:
    found = model_settings.models(db, workspace)
    return ModelSettingsOut(
        roles=[
            RunRoleOut(role=r, provider=m.provider, model=m.model, local=m.local, chosen=m.chosen)
            for r in model_settings.ROLES
            if (m := found.roles.get(r)) is not None
        ],
        installation=[
            RunRoleOut(role=r, provider=m.provider, model=m.model, local=m.local, chosen=False)
            for r in model_settings.ROLES
            if (m := found.installation.get(r)) is not None
        ],
        offers=[
            ModelOfferOut(
                provider=o.provider, local=o.local, models=list(o.models), problem=o.problem, reported_at=o.reported_at
            )
            for _, o in sorted(found.offers.items())
        ],
        local_only=found.settings.local_only,
    )


@router.get("/models", response_model=ModelSettingsOut, responses=_READ)
def read_models(workspace_id: str, db: DbDep, user: UserDep) -> ModelSettingsOut:
    """Which model does each role, the installation's own, what each provider offers, and the local-only rule."""
    return _models_out(db, _workspace(db, user, workspace_id, Role.VIEWER))


@router.put(
    "/models",
    response_model=ModelSettingsOut,
    responses=_READ | {403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def set_models(workspace_id: str, body: ModelSettingsRequest, db: DbDep, user: UserDep) -> ModelSettingsOut:
    """Choose each role's model from what is offered, and whether everything must stay on this installation.
    It takes effect at the next run started; a run under way keeps the models it was started with."""
    workspace = _workspace(db, user, workspace_id, Role.OWNER)
    chosen = {role: (m.model_dump() if m is not None else None) for role, m in body.roles.items()}
    model_settings.change(db, workspace, chosen, body.local_only, actor=user, at=now())
    db.commit()
    return _models_out(db, workspace)


@router.post(
    "/models/refresh",
    status_code=202,
    response_model=ModelSettingsOut,
    responses=_READ | {403: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def refresh_models(workspace_id: str, db: DbDep, user: UserDep, jobs: JobsDep) -> ModelSettingsOut:
    """Ask the runner to list again what each provider offers. It does so when it is free: a run under way
    is not interrupted for it. The answer is what is known now; read again for what it finds."""
    workspace = _workspace(db, user, workspace_id, Role.OWNER)
    try:
        jobs.send(REFRESH_MODELS, "models")
    except JobsUnavailable as e:
        raise ApiError(
            503, "queue_unavailable", "The runner could not be asked: the job queue is not answering."
        ) from e
    return _models_out(db, workspace)


def _defaults_out(db: DbDep, workspace: uuid.UUID, most_tasks: int) -> RunDefaultsOut:
    chosen = workspace_settings.run_settings(db, workspace)
    return RunDefaultsOut(
        **model_settings.run_defaults(chosen, most_tasks), max_tasks=most_tasks, set_by_workspace=bool(chosen.defaults)
    )


@router.get("/run-defaults", response_model=RunDefaultsOut, responses=_READ)
def read_run_defaults(workspace_id: str, db: DbDep, user: UserDep, settings: SettingsDep) -> RunDefaultsOut:
    """What the start form begins with in this workspace."""
    return _defaults_out(db, _workspace(db, user, workspace_id, Role.VIEWER), settings.max_run_tasks)


@router.put(
    "/run-defaults",
    response_model=RunDefaultsOut,
    responses=_READ | {403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def set_run_defaults(
    workspace_id: str, body: RunDefaults, db: DbDep, user: UserDep, settings: SettingsDep
) -> RunDefaultsOut:
    """Set what a run starts with. An editor still changes any of it for a run; nothing here reaches the
    checks or the limits on queries."""
    workspace = _workspace(db, user, workspace_id, Role.OWNER)
    model_settings.change_run_defaults(db, workspace, body.model_dump(), settings.max_run_tasks, actor=user, at=now())
    db.commit()
    return _defaults_out(db, workspace, settings.max_run_tasks)
