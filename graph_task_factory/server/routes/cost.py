"""A workspace's cost: what its model work came to, and its monthly limit (docs/product/R6.md).

Every member reads it; only an owner sets the limit. Prices are the
installation's, set with the admin command, and are only shown here.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from graph_task_factory.server import access
from graph_task_factory.server import cost as rules
from graph_task_factory.server.access import Role
from graph_task_factory.server.deps import DbDep, SettingsDep, UserDep
from graph_task_factory.server.errors import ErrorResponse, not_found
from graph_task_factory.server.identity import now
from graph_task_factory.server.routes.schemas import (
    CostByKindOut,
    CostByModelOut,
    CostLimitRequest,
    CostMonthOut,
    CostOut,
    ModelNameOut,
    PriceOut,
    SpentOut,
)

router = APIRouter(prefix="/api/workspaces/{workspace_id}/cost", tags=["cost"])

_READ = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}


def _workspace(db: DbDep, user: UserDep, workspace_id: str, needed: Role) -> uuid.UUID:
    try:
        wanted = uuid.UUID(workspace_id)
    except ValueError:
        raise not_found() from None
    access.membership(db, user, wanted, needed)
    return wanted


def _out(db: DbDep, settings: SettingsDep, workspace: uuid.UUID) -> CostOut:
    found = rules.view(db, workspace, now())
    return CostOut(
        currency=settings.currency,
        month=found.month,
        spent=SpentOut(**rules.spent_as_data(found.spent)),
        limit=rules.cost.said(found.limit) if found.limit is not None else None,
        limit_reached=found.limit_reached,
        ceiling=rules.cost.said(found.ceiling) if found.ceiling is not None else None,
        by_kind=[CostByKindOut(kind=kind, **rules.spent_as_data(s)) for kind, s in found.by_kind],
        by_model=[CostByModelOut(provider=p, model=m, **rules.spent_as_data(s)) for p, m, s in found.by_model],
        earlier=[CostMonthOut(month=month, **rules.spent_as_data(s)) for month, s in found.earlier],
        prices=[
            PriceOut(
                provider=p.provider,
                model=p.model,
                sent=rules.cost.said(p.sent),
                received=rules.cost.said(p.received),
                since=p.from_at,
            )
            for p in found.prices
        ],
        no_price=[ModelNameOut(provider=p, model=m) for p, m in found.no_price],
    )


@router.get("", response_model=CostOut, responses=_READ)
def read_cost(workspace_id: str, db: DbDep, user: UserDep, settings: SettingsDep) -> CostOut:
    """What the workspace's model work came to this month and in earlier months, its limit, and the prices in
    force. It is this application's count of tokens at the prices set here, not a provider's bill."""
    return _out(db, settings, _workspace(db, user, workspace_id, Role.VIEWER))


@router.put(
    "/limit",
    response_model=CostOut,
    responses=_READ | {403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def set_limit(workspace_id: str, body: CostLimitRequest, db: DbDep, user: UserDep, settings: SettingsDep) -> CostOut:
    """Set the most the workspace's model work may cost in a calendar month, or remove the limit. Only an owner
    may. At the limit, new work that asks a model is refused and work under way stops before its next task."""
    workspace = _workspace(db, user, workspace_id, Role.OWNER)
    rules.set_limit(db, settings, workspace, body.limit, actor=user, at=now())
    db.commit()
    return _out(db, settings, workspace)
