"""Which model does each role in a workspace, and the rule that keeps everything local (docs/platform/P7.md).

A workspace chooses among the models the installation offers. The installation
keeps its providers' addresses and its key in the runner's environment; what is
here and in the platform database is names.

- **What is offered** is what the runner last listed from each provider.
- **A role the workspace has not chosen uses the installation's own model** for
  it, which the runner reported when it started.
- **A choice is checked against what is offered when it is saved.** It is not
  checked again when a run starts: a model that has since gone fails the run
  with that reason, and no other model is used in its place.
- **Local only**: when the workspace requires it, every role must use a
  provider whose prompts stay on this installation, or nothing is saved and no
  run starts.

Whether a provider is local is what the runner reported of it. One the runner
has not reported is taken as not local: the cautious reading.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import runs, workspace_settings
from graph_task_factory.dal.models import ModelOffer, ModelRole, User
from graph_task_factory.dal.workspace_settings import RunSettings
from graph_task_factory.server import audit
from graph_task_factory.server.errors import ApiError
from graph_task_factory.utils.solvers import WAYS_OF_SHOWING

# The four roles in the order a run uses them, and the three a run cannot do without.
ROLES = ("designer", "author", "solver", "describer")
NEEDED_ROLES = ("designer", "author", "solver")


@dataclass(frozen=True)
class RoleChoice:
    """The model one role is done by in a workspace."""

    role: str
    provider: str
    model: str
    # Whether its prompts stay on this installation's machine.
    local: bool
    # Whether the workspace chose it. Otherwise it is the installation's own.
    chosen: bool


@dataclass(frozen=True)
class Models:
    """A workspace's models as they stand: each role's, the installation's own, what is offered, and the rule."""

    roles: dict[str, RoleChoice]
    installation: dict[str, ModelRole]
    offers: dict[str, ModelOffer]
    settings: RunSettings


def _local(offers: dict[str, ModelOffer], provider: str) -> bool:
    offer = offers.get(provider)
    return offer.local if offer is not None else False


def models(db: Db, workspace_id: uuid.UUID) -> Models:
    """Which model each role uses in the workspace: its own choice, or else the installation's."""
    installation, offers = runs.models(db), runs.offers(db)
    chosen = workspace_settings.run_settings(db, workspace_id)
    roles = {}
    for role in ROLES:
        if role in chosen.role_models:
            wanted = chosen.role_models[role]
            provider, model = str(wanted.get("provider", "")), str(wanted.get("model", ""))
            roles[role] = RoleChoice(role, provider, model, _local(offers, provider), chosen=True)
        elif role in installation:
            own = installation[role]
            roles[role] = RoleChoice(role, own.provider, own.model, own.local, chosen=False)
    return Models(roles=roles, installation=installation, offers=offers, settings=chosen)


def not_local(found: Models) -> list[str]:
    """The roles a run needs whose prompts would leave the installation."""
    return [r for r in NEEDED_ROLES if r in found.roles and found.roles[r].model and not found.roles[r].local]


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid_models", message)


def _offered(offers: dict[str, ModelOffer], role_models: dict[str, dict[str, str] | None]) -> dict[str, dict[str, str]]:
    """The choices given, each checked to be a role and a model its provider offers. A role given as None is
    left out. Raises with which choice cannot be used, and why."""
    kept: dict[str, dict[str, str]] = {}
    for role, wanted in role_models.items():
        if role not in ROLES:
            raise _invalid(f"{role!r} is not a role.")
        if wanted is None:
            continue
        provider, model = wanted["provider"], wanted["model"]
        offer = offers.get(provider)
        if offer is None:
            raise _invalid(f"This installation has no provider called {provider!r}.")
        if offer.problem:
            raise _invalid(f"What that provider offers is not known: {offer.problem} Refresh, and choose again.")
        if model not in offer.models:
            raise _invalid(f"{model!r} is not among the models offered for the {role}. Refresh, and choose again.")
        kept[role] = {"provider": provider, "model": model}
    return kept


def for_run(db: Db, found: Models, own: dict[str, dict[str, str] | None]) -> dict[str, RoleChoice]:
    """Each role's model for one run: the workspace's, with the run's own choices laid over (MOD-10).

    A run's own choice is checked as a workspace's is, and a workspace that
    keeps everything on the installation is not got round by a run: a choice
    that is not local is refused.
    """
    chosen = _offered(found.offers, own)
    roles = dict(found.roles)
    for role, wanted in chosen.items():
        local = _local(found.offers, wanted["provider"])
        roles[role] = RoleChoice(role, wanted["provider"], wanted["model"], local, chosen=True)
    if found.settings.local_only:
        leaving = [r for r in NEEDED_ROLES if r in roles and roles[r].model and not roles[r].local]
        if leaving:
            raise _invalid(
                "This workspace keeps everything on this installation, and the "
                f"{', '.join(leaving)} would use a model that does not."
            )
    return roles


def for_solvers(found: Models, solvers: list[dict[str, str]]) -> list[dict[str, str]]:
    """An evaluation's solvers, each checked: a way of showing that is one, and a model its provider offers.

    A workspace that keeps everything on the installation is not got round by
    an evaluation: a solver whose model is not local is refused.
    """
    kept = []
    for solver in solvers:
        if solver["show"] not in WAYS_OF_SHOWING:
            raise _invalid(f"{solver['show']!r} is not a way of showing a solver the database.")
        chosen = _offered(found.offers, {"solver": {"provider": solver["provider"], "model": solver["model"]}})
        kept.append({"show": solver["show"], **chosen["solver"]})
    if found.settings.local_only and any(not _local(found.offers, s["provider"]) for s in kept):
        raise _invalid(
            "This workspace keeps everything on this installation, and a solver would use a model that does not."
        )
    return kept


# What a run starts with where a workspace has set nothing. Guesses: enough tasks to see what a graph
# gives in a few minutes, every shape, and the engine's own limits on joins and repairs.
RUN_DEFAULTS = {"count": 6, "shapes": ["filter", "join", "aggregate", "ranking"], "max_joins": 3, "repairs": 2}
SHAPES = ("filter", "join", "aggregate", "ranking")


def run_defaults(settings: RunSettings, most_tasks: int) -> dict[str, Any]:
    """What the start form begins with: the workspace's where it set one, else the installation's. Never more
    tasks than the installation allows in one run."""
    merged = RUN_DEFAULTS | {k: v for k, v in settings.defaults.items() if k in RUN_DEFAULTS}
    return merged | {"count": min(int(merged["count"]), most_tasks)}


def change_run_defaults(
    db: Db, workspace_id: uuid.UUID, wanted: dict[str, Any], most_tasks: int, *, actor: User, at: datetime
) -> bool:
    """Set what a run starts with, with the audit entry. Does not commit. False when nothing changed."""
    if wanted["count"] > most_tasks:
        raise ApiError(422, "invalid_run_defaults", f"A run can be asked for at most {most_tasks} tasks.")
    shapes = [s for s in SHAPES if s in wanted["shapes"]]
    kept = {"count": wanted["count"], "shapes": shapes, "max_joins": wanted["max_joins"], "repairs": wanted["repairs"]}
    before = workspace_settings.run_settings(db, workspace_id)
    if before.defaults == kept:
        return False
    after = RunSettings(role_models=before.role_models, local_only=before.local_only, defaults=kept)
    workspace_settings.set_run_settings(db, workspace_id, after, actor.id, at)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="workspace.run_defaults_changed",
        workspace_id=workspace_id,
        target="run defaults",
        details=kept,
    )
    return True


def change(
    db: Db,
    workspace_id: uuid.UUID,
    role_models: dict[str, dict[str, str] | None],
    local_only: bool,
    *,
    actor: User,
    at: datetime,
) -> bool:
    """Set which model each role uses and whether everything stays local, with the audit entry. Does not commit.

    A role given as None goes back to the installation's own model. Refused,
    with the reason, when a role is not one, a model is not among those its
    provider offers, or the rule would be broken. False when nothing changed.
    """
    offers = runs.offers(db)
    kept = _offered(offers, role_models)
    before = workspace_settings.run_settings(db, workspace_id)
    after = RunSettings(role_models=kept, local_only=local_only, defaults=before.defaults)
    if after == before:
        return False
    if local_only:
        # Checked on what the choices would be, before anything is written: a refusal leaves nothing behind.
        installation = runs.models(db)
        leaving = []
        for role in NEEDED_ROLES:
            if role in kept:
                stays = _local(offers, kept[role]["provider"])
            else:
                stays = role not in installation or not installation[role].model or installation[role].local
            if not stays:
                leaving.append(role)
        if leaving:
            raise _invalid(
                "To keep everything on this installation, every role needs a local model. "
                f"The {', '.join(leaving)} would use one that is not."
            )
    workspace_settings.set_run_settings(db, workspace_id, after, actor.id, at)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="workspace.model_settings_changed",
        workspace_id=workspace_id,
        target="models",
        details={
            "roles": {role: f"{m['provider']} {m['model']}" for role, m in sorted(kept.items())},
            "local_only": local_only,
        },
    )
    return True
