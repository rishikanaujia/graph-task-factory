"""Runs, as the API handles them: whether one may start, starting, cancelling and carrying on (docs/platform/P5.md).

The API carries no run out. It adds the record, sends the job by name with the
record's id, and reads what the runner stores. It is given none of the models'
settings: which model each role uses is read from what the runner wrote to the
platform database when it started.

A run sends parts of a graph to a model, so it starts only from a graph that is
what the workspace has decided it should be. Each refusal says what to do.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import builds, decisions, runs, workspace_settings
from graph_task_factory.dal.models import Connection, GraphBuild, Run, User
from graph_task_factory.server import audit, model_settings
from graph_task_factory.server import cost as cost_rules
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.jobs import Jobs, JobsUnavailable
from graph_task_factory.server.model_settings import RoleChoice
from graph_task_factory.server.settings import Settings
from graph_task_factory.utils.jobs import RUN_TASKS
from graph_task_factory.utils.personal_data import PersonalDataSettings

# The roles a run cannot do without (the describer is used for an advisory check only), and all four in order.
NEEDED_ROLES, ROLES = model_settings.NEEDED_ROLES, model_settings.ROLES
# A seed is a whole number that fits the column it is kept in.
MAX_SEED = 2**31 - 1


@dataclass(frozen=True)
class Readiness:
    """Whether a run of a connection may start now, and what one would send where."""

    # Empty when a run may start. Otherwise one word and a sentence saying what to do.
    code: str = ""
    reason: str = ""
    graph: GraphBuild | None = None
    # Each role's model in this workspace: its own choice, or else the installation's.
    models: dict[str, RoleChoice] = field(default_factory=dict)
    personal: PersonalDataSettings = PersonalDataSettings()
    # The workspace's models with what is offered, for a run that names some of its own.
    chosen: model_settings.Models | None = None

    @property
    def ready(self) -> bool:
        return not self.code


def _build_settings(data: dict[str, Any]) -> dict[str, Any]:
    """The personal-data settings that decide what a build marks. Whether names are kept from the model is
    not one of them: it is used when tasks are generated, and changing it needs no build."""
    return {k: v for k, v in data.items() if k != "hide_names"}


def readiness(db: Db, settings: Settings, connection: Connection, at: datetime) -> Readiness:
    """Why a run of this connection may not start now, or that it may. Reads only."""
    graph = builds.current(db, [connection.id]).get(connection.id)
    chosen = model_settings.models(db, connection.workspace_id)
    models = chosen.roles
    personal = workspace_settings.personal_data(db, connection.workspace_id)
    found = {"graph": graph, "models": models, "personal": personal, "chosen": chosen}

    def refused(code: str, reason: str) -> Readiness:
        return Readiness(code=code, reason=reason, **found)

    if any(role not in models for role in NEEDED_ROLES):
        return refused(
            "no_runner",
            "No service that generates tasks has started on this installation, so it is not known which models "
            "a run would use.",
        )
    unnamed = [role for role in NEEDED_ROLES if not models[role].model]
    if unnamed:
        return refused(
            "no_model",
            f"No model is set for the {', '.join(unnamed)}. An owner chooses one in Settings, Models.",
        )
    if chosen.settings.local_only:
        leaving = model_settings.not_local(chosen)
        if leaving:
            return refused(
                "not_local",
                "This workspace keeps everything on this installation, and the "
                f"{', '.join(leaving)} would use a model that does not. An owner changes either in Settings, Models.",
            )
    stale = graph_not_as_decided(db, connection, graph, personal)
    if stale is not None:
        return refused(*stale)
    latest = runs.latest(db, [connection.id]).get(connection.id)
    if latest is not None and runs.unfinished(latest):
        if runs.as_read(latest, at, settings.run_patience) == runs.INTERRUPTED:
            return refused("run_interrupted", "A run of this connection was interrupted. Carry it on, or cancel it.")
        return refused("already_running", "A run of this connection is already under way.")
    # Last, so that what is wrong with the connection is said first: the workspace's monthly limit.
    asked = [{"provider": m.provider, "model": m.model} for m in models.values()]
    over = cost_rules.stops(db, settings, connection.workspace_id, at, asked)
    if over is not None:
        return refused(*over)
    return Readiness(**found)


def graph_not_as_decided(
    db: Db, connection: Connection, graph: GraphBuild | None, personal: PersonalDataSettings
) -> tuple[str, str] | None:
    """Why the connection's graph is not what the workspace decided, as a code and a sentence; None when it is.

    The one place this is decided. A run makes tasks from the graph and an
    evaluation shows it to solvers, so both start only from a graph with no
    decisions waiting, built with the personal-data settings as they are.
    """
    if graph is None:
        return "no_graph", "This connection has no graph yet. Build its graph first."
    waiting = len(_differing(decisions.snapshot(db, connection.id), graph.decisions))
    if waiting:
        return (
            "decisions_waiting",
            f"{waiting} {'decision is' if waiting == 1 else 'decisions are'} not in the graph yet. "
            "Build the graph again, so that what was decided is in it.",
        )
    built_with = (graph.report or {}).get("personal_data_settings")
    if built_with is None or _build_settings(built_with) != _build_settings(personal.as_data()):
        return (
            "settings_changed",
            "The workspace's personal-data settings have changed since this graph was built. "
            "Build the graph again, so that what is sent to a model follows them.",
        )
    return None


def _differing(now: dict[str, Any], applied: dict[str, Any] | None) -> set[tuple]:
    """The decisions that are not as the graph was built with: made, changed or taken back since."""
    current, then = decisions.as_map(now), decisions.as_map(applied)
    return {thing for thing in current.keys() | then.keys() if current.get(thing) != then.get(thing)}


def start(
    db: Db,
    settings: Settings,
    connection: Connection,
    asked: dict[str, Any],
    seed: int | None,
    *,
    actor: User,
    at: datetime,
    own_models: dict[str, dict[str, str] | None] | None = None,
) -> Run:
    """Add a queued run and its audit entry. Does not commit. Refused, with the reason, when one may not start.

    `own_models` are the roles this run does with another model than the workspace's.
    """
    ready = readiness(db, settings, connection, at)
    if not ready.ready or ready.graph is None or ready.chosen is None:
        raise ApiError(409, ready.code, ready.reason)
    models = model_settings.for_run(db, ready.chosen, own_models or {})
    # Again, with the models this run names for itself: one of them may have no price.
    named = [{"provider": m.provider, "model": m.model} for m in models.values()]
    cost_rules.refuse_if_stopped(db, settings, connection.workspace_id, at, named)
    # Fixed now, so that what the start form said is what is done, whatever the setting becomes meanwhile.
    asked = asked | {"hide_personal_names": ready.personal.hide_names}
    # The models too: the runner uses exactly these, and one that has gone fails the run with no substitute.
    asked["models"] = {
        role: {"provider": m.provider, "model": m.model} for role, m in sorted(models.items()) if m.model
    }
    chosen = seed if seed is not None else secrets.randbelow(MAX_SEED + 1)
    try:
        run = runs.start(db, connection.id, ready.graph.id, asked, chosen, actor.id, at)
    except runs.AlreadyRunning as e:
        raise ApiError(409, "already_running", "A run of this connection is already under way.") from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="run.started",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={
            "id": str(connection.id),
            "run": str(run.id),
            "asked": {k: v for k, v in asked.items() if k != "models"},
            "seed": chosen,
            "models": {role: f"{m.provider} {m.model}" for role, m in sorted(models.items())},
            # The roles this run does with another model than the workspace's.
            "own_models": sorted(role for role, wanted in (own_models or {}).items() if wanted is not None),
        },
    )
    return run


def send(db: Db, jobs: Jobs, run: Run, at: datetime) -> bool:
    """Hand a committed run to the runner. If that cannot be done, mark it failed, commit, and return False."""
    try:
        jobs.send(RUN_TASKS, str(run.id))
        return True
    except JobsUnavailable:
        runs.fail_unstarted(db, run, at, "The run could not be started: the job queue is not answering.")
        db.commit()
        db.refresh(run)
        return False


def cancel(db: Db, settings: Settings, connection: Connection, run: Run, *, actor: User, at: datetime) -> None:
    """Ask for a run to stop, with its audit entry. Does not commit. Nothing happens to one that has ended."""
    if not runs.unfinished(run):
        return
    runs.cancel(db, run, at, settings.run_patience)
    audit.record(
        db,
        at=at,
        actor=actor,
        action="run.cancelled",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"id": str(connection.id), "run": str(run.id)},
    )


def resume(db: Db, settings: Settings, connection: Connection, run: Run, *, actor: User, at: datetime) -> None:
    """Put a run that stopped at the workspace's limit back in the queue, with its audit entry. Does not
    commit, and does not send it: the caller commits, then sends.

    Refused while the limit still stops it, for the reason the limit gives, and
    while the connection has another run under way.
    """
    models = (run.asked.get("models") or {}).values()
    cost_rules.refuse_if_stopped(db, settings, connection.workspace_id, at, models)
    try:
        resumed = runs.resume(db, run)
    except runs.AlreadyRunning as e:
        raise ApiError(
            409, "already_running", "Another run of this connection is under way. Carry this one on when it ends."
        ) from e
    if not resumed:
        raise ApiError(409, "not_stopped", "Only a run that was interrupted or stopped at the limit is carried on.")
    audit.record(
        db,
        at=at,
        actor=actor,
        action="run.carried_on",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"id": str(connection.id), "run": str(run.id), "after": "stopped at the limit"},
    )


def carry_on(
    db: Db, settings: Settings, jobs: Jobs, connection: Connection, run: Run, *, actor: User, at: datetime
) -> None:
    """Send an interrupted run to the runner again, with its audit entry. Does not commit.

    Only a run that is interrupted: one at work needs nothing, and one that has
    ended is not started again. The runner claims it, so sending it twice is
    sending it once.
    """
    if runs.as_read(run, at, settings.run_patience) != runs.INTERRUPTED or run.cancel_requested:
        raise ApiError(409, "not_interrupted", "Only a run that was interrupted can be carried on.")
    try:
        jobs.send(RUN_TASKS, str(run.id))
    except JobsUnavailable as e:
        raise ApiError(
            503, "queue_unavailable", "The run could not be carried on: the job queue is not answering."
        ) from e
    audit.record(
        db,
        at=at,
        actor=actor,
        action="run.carried_on",
        workspace_id=connection.workspace_id,
        target=connection.name,
        details={"id": str(connection.id), "run": str(run.id)},
    )
