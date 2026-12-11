"""Cost, as the API handles it: what a workspace spent, its monthly limit, and refusing work at the limit
(docs/product/R6.md).

The rules are the platform's own (`dal/cost.py`): what a line cost was decided
when it was written, a model with no price has a cost that is not known, and
`refusal` is the one answer to whether a limit stops work. This module reads
them for a page and asks them for each route that would start work that asks
a model.

Every amount leaves here as text, with the installation's currency beside it.
A total always carries how many requests are not in it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import cost
from graph_task_factory.dal.models import ModelPrice, UsageLine, User
from graph_task_factory.server import audit, model_settings
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.settings import Settings

# How many earlier months a page is given. A year, so that the same month last year is there.
EARLIER_MONTHS = 12


def stops(
    db: Db, settings: Settings, workspace_id: uuid.UUID, at: datetime, models: Iterable[Mapping[str, str]] = ()
) -> tuple[str, str] | None:
    """Why the workspace's limit refuses work that would ask these models now, as a code and a sentence; None
    when it does not. If the month's cost cannot be read the request fails, and nothing is started."""
    named = [{"provider": m["provider"], "model": m["model"]} for m in models if m.get("model")]
    refused = cost.refusal(db, workspace_id, at, named, settings.currency)
    return (refused.code, refused.reason) if refused is not None else None


def refuse_if_stopped(
    db: Db, settings: Settings, workspace_id: uuid.UUID, at: datetime, models: Iterable[Mapping[str, str]]
) -> None:
    """Raise the refusal, for a route that is about to start work with exactly these models."""
    refused = stops(db, settings, workspace_id, at, models)
    if refused is not None:
        raise ApiError(409, *refused)


def spent_as_data(s: cost.Spent) -> dict[str, Any]:
    return {
        "requests": s.requests,
        # Named without the word: no response has a field that could be taken for a secret.
        "sent": s.prompt_tokens,
        "received": s.completion_tokens,
        "cost": cost.said(s.cost),
        "unpriced": s.unpriced,
        "unreported": s.unreported,
        "complete": s.complete,
    }


def of_records(db: Db, settings: Settings, kind: str, ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """What each run, evaluation or edit cost, by model, as its answer carries it."""
    out = {}
    for record_id, lines in cost.of_records(db, kind, ids).items():
        out[record_id] = {
            "currency": settings.currency,
            **spent_as_data(cost.total(s for _, _, s in lines)),
            "lines": [{"provider": p, "model": m, **spent_as_data(s)} for p, m, s in lines],
            "for_each_accepted_task": None,
        }
    return out


def of_record(db: Db, settings: Settings, kind: str, record_id: uuid.UUID, accepted: int = 0) -> dict[str, Any]:
    """One record's cost. For a run with accepted tasks, also what that is for each; never when part of the
    cost is not known."""
    found = of_records(db, settings, kind, [record_id])[record_id]
    whole = cost.total(s for _, _, s in cost.of_records(db, kind, [record_id])[record_id])
    if accepted > 0 and whole.complete and whole.requests:
        found["for_each_accepted_task"] = cost.said(whole.cost / accepted)
    return found


@dataclass(frozen=True)
class View:
    """What the cost page is given."""

    month: str
    spent: cost.Spent
    limit: Decimal | None
    # The highest an owner may set the limit, set by whoever runs the installation; None: no ceiling.
    ceiling: Decimal | None
    by_kind: list[tuple[str, cost.Spent]]
    by_model: list[tuple[str, str, cost.Spent]]
    earlier: list[tuple[str, cost.Spent]]
    prices: list[ModelPrice]
    # The models this workspace's roles would use that have no price: with a limit, they cannot be used.
    no_price: list[tuple[str, str]]

    @property
    def limit_reached(self) -> bool:
        return self.limit is not None and self.spent.cost >= self.limit


def view(db: Db, workspace_id: uuid.UUID, at: datetime) -> View:
    """This month so far and earlier months, the limit, and the prices in force. Reads only."""
    start, end = cost.month_of(at)
    used = sorted({(r.provider, r.model) for r in model_settings.models(db, workspace_id).roles.values() if r.model})
    return View(
        month=f"{start:%Y-%m}",
        spent=cost.spent(db, workspace_id, start, end),
        limit=cost.limit_of(db, workspace_id),
        ceiling=cost.ceiling_of(db, workspace_id),
        by_kind=[(key[0], s) for key, s in cost.by(db, workspace_id, start, end, UsageLine.kind)],
        by_model=[
            (key[0], key[1], s) for key, s in cost.by(db, workspace_id, start, end, UsageLine.provider, UsageLine.model)
        ],
        earlier=cost.months(db, workspace_id, start, EARLIER_MONTHS),
        prices=cost.prices(db, at),
        no_price=[(p, m) for p, m in used if cost.price_at(db, p, m, at) is None],
    )


def set_limit(
    db: Db, settings: Settings, workspace_id: uuid.UUID, limit: str | None, *, actor: User, at: datetime
) -> None:
    """Set the monthly limit, or remove it with None, with its audit entry. Does not commit."""
    before = cost.limit_of(db, workspace_id)
    try:
        now = cost.set_limit(db, workspace_id, limit, actor.id, at)
    except cost.CostError as e:
        raise ApiError(422, "invalid_limit", str(e)) from e
    if now == before:
        return
    audit.record(
        db,
        at=at,
        actor=actor,
        action="workspace.cost_limit_changed",
        workspace_id=workspace_id,
        target="monthly limit",
        details={
            "limit": cost.said(now) if now is not None else None,
            "was": cost.said(before) if before is not None else None,
            "currency": settings.currency,
        },
    )
