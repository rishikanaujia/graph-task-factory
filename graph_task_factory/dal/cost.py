"""What model work used and cost: usage lines, prices, a month's cost, and a workspace's limit
(docs/product/R6.md).

**A line is costed when it is written, at the price in force then, and keeps
that price.** A later price changes no earlier line. Lines and prices are
added and never changed; the database refuses.

**A model with no price has no cost, and never a cost of nothing.** Its line
has no cost at all, and every total that includes it says how many requests
are not in it. A request whose provider gave no token count is in no cost
either, and is counted as such.

**A month is a calendar month in UTC.**

**A limit fails closed.** `refusal` answers whether work that asks a model
may go on: not when the month's cost has reached the limit, and, with a limit
set, not with a model that has no price, whose cost could not be counted.

Nothing here commits.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import USAGE_KINDS, ModelPrice, UsageLine, WorkspaceCostSettings

MILLION = Decimal(1_000_000)
# Amounts are kept to six places: a price for a million tokens gives a cost for one token of that order.
_PLACES = Decimal("0.000001")
# The largest price or limit taken. A bound: nothing costs this for a million tokens.
MAX_AMOUNT = Decimal("1000000000")


class CostError(Exception):
    """A price or a limit that cannot be taken, with why, for the person who gave it."""


def amount(text: object, what: str) -> Decimal:
    """A price or a limit as a number: not negative, not beyond the bound, to six places. Raises `CostError`."""
    try:
        value = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise CostError(f"{what} must be a number, such as 2.50.") from None
    if not value.is_finite() or value < 0:
        raise CostError(f"{what} cannot be negative.")
    if value > MAX_AMOUNT:
        raise CostError(f"{what} is too large.")
    return value.quantize(_PLACES, rounding=ROUND_HALF_UP)


def said(value: Decimal) -> str:
    """An amount as a person reads it: at least two places, and no more than it needs. "2.50", "0.004125"."""
    text = f"{value.quantize(_PLACES, rounding=ROUND_HALF_UP):f}"
    whole, _, places = text.partition(".")
    return f"{whole}.{places.rstrip('0').ljust(2, '0')}"


def set_price(
    db: Session, provider: str, model: str, sent: object, received: object, by: str, at: datetime
) -> ModelPrice:
    """Set what a provider's model costs from now on. Earlier prices are kept. Raises `CostError`."""
    provider, model = provider.strip(), model.strip()
    if not provider or not model:
        raise CostError("A price is for a provider and a model.")
    price = ModelPrice(
        provider=provider,
        model=model,
        sent=amount(sent, "The price for tokens sent"),
        received=amount(received, "The price for tokens received"),
        from_at=at,
        set_by=by,
    )
    db.add(price)
    db.flush()
    return price


def price_at(db: Session, provider: str, model: str, at: datetime) -> ModelPrice | None:
    """The price in force for a model at a moment: the latest that had begun. None when none had."""
    return db.scalars(
        select(ModelPrice)
        .where(ModelPrice.provider == provider, ModelPrice.model == model, ModelPrice.from_at <= at)
        .order_by(ModelPrice.from_at.desc(), ModelPrice.id)
        .limit(1)
    ).first()


def prices(db: Session, at: datetime) -> list[ModelPrice]:
    """The price in force now for every model that has one, by provider and model."""
    held: dict[tuple[str, str], ModelPrice] = {}
    found = db.scalars(select(ModelPrice).where(ModelPrice.from_at <= at).order_by(ModelPrice.from_at, ModelPrice.id))
    for price in found:
        held[(price.provider, price.model)] = price
    return [held[key] for key in sorted(held)]


def cost_of(price: ModelPrice | None, prompt_tokens: int, completion_tokens: int) -> Decimal | None:
    """What tokens cost at a price. None with no price: not known."""
    if price is None:
        return None
    total = (Decimal(prompt_tokens) * price.sent + Decimal(completion_tokens) * price.received) / MILLION
    return total.quantize(_PLACES, rounding=ROUND_HALF_UP)


def record(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    kind: str,
    record_id: uuid.UUID,
    used: Iterable[Any],
    at: datetime,
) -> list[UsageLine]:
    """Add a line for each model asked, costed at the price in force now. `used` are the engine's own counts
    (provider, model, requests, prompt_tokens, completion_tokens, unreported); one asked nothing adds no line."""
    if kind not in USAGE_KINDS:
        raise ValueError(f"{kind!r} is not a kind of work that asks a model")
    lines = []
    for u in used:
        if u.requests <= 0:
            continue
        price = price_at(db, u.provider, u.model, at)
        lines.append(
            UsageLine(
                workspace_id=workspace_id,
                connection_id=connection_id,
                kind=kind,
                record_id=record_id,
                provider=u.provider,
                model=u.model,
                requests=u.requests,
                prompt_tokens=u.prompt_tokens,
                completion_tokens=u.completion_tokens,
                unreported=u.unreported,
                price_sent=price.sent if price is not None else None,
                price_received=price.received if price is not None else None,
                cost=cost_of(price, u.prompt_tokens, u.completion_tokens),
                at=at,
            )
        )
    db.add_all(lines)
    db.flush()
    return lines


def month_of(at: datetime) -> tuple[datetime, datetime]:
    """The calendar month, in UTC, that a moment is in: its first instant, and the first instant of the next."""
    at = at.astimezone(UTC)
    start = datetime(at.year, at.month, 1, tzinfo=UTC)
    following = datetime(at.year + (at.month == 12), at.month % 12 + 1, 1, tzinfo=UTC)
    return start, following


@dataclass(frozen=True)
class Spent:
    """What some lines come to. `cost` is of the requests that could be costed; the two counts say what is not in it."""

    requests: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: Decimal = Decimal(0)
    # Requests to a model that had no price: their cost is not known, and is not in `cost`.
    unpriced: int = 0
    # Requests whose provider gave no token count: their tokens are in no total, nor in `cost`.
    unreported: int = 0

    @property
    def complete(self) -> bool:
        """Whether `cost` is the whole of it: every request priced and counted."""
        return self.unpriced == 0 and self.unreported == 0


_SUMS = (
    func.coalesce(func.sum(UsageLine.requests), 0),
    func.coalesce(func.sum(UsageLine.prompt_tokens), 0),
    func.coalesce(func.sum(UsageLine.completion_tokens), 0),
    func.coalesce(func.sum(UsageLine.cost), 0),
    func.coalesce(func.sum(UsageLine.requests).filter(UsageLine.cost.is_(None)), 0),
    func.coalesce(func.sum(UsageLine.unreported), 0),
)


def _spent(row: Any) -> Spent:
    return Spent(int(row[0]), int(row[1]), int(row[2]), Decimal(row[3]), int(row[4]), int(row[5]))


def spent(db: Session, workspace_id: uuid.UUID, start: datetime, end: datetime) -> Spent:
    """What a workspace's model work came to between two moments."""
    row = db.execute(
        select(*_SUMS).where(UsageLine.workspace_id == workspace_id, UsageLine.at >= start, UsageLine.at < end)
    ).one()
    return _spent(row)


def by(
    db: Session, workspace_id: uuid.UUID, start: datetime, end: datetime, *columns: Any
) -> list[tuple[tuple, Spent]]:
    """A workspace's cost between two moments, grouped by the columns given (of `UsageLine`), most costly first."""
    rows = db.execute(
        select(*columns, *_SUMS)
        .where(UsageLine.workspace_id == workspace_id, UsageLine.at >= start, UsageLine.at < end)
        .group_by(*columns)
    ).all()
    found = [(tuple(row[: len(columns)]), _spent(row[len(columns) :])) for row in rows]
    return sorted(found, key=lambda entry: (-entry[1].cost, -entry[1].requests, [str(part) for part in entry[0]]))


def months(db: Session, workspace_id: uuid.UUID, before: datetime, most: int) -> list[tuple[str, Spent]]:
    """A workspace's cost in each calendar month (UTC) before a moment that had any, latest first, as "2026-11"."""
    month = func.to_char(func.timezone("UTC", UsageLine.at), "YYYY-MM")
    rows = db.execute(
        select(month, *_SUMS)
        .where(UsageLine.workspace_id == workspace_id, UsageLine.at < before)
        .group_by(month)
        .order_by(month.desc())
        .limit(most)
    ).all()
    return [(row[0], _spent(row[1:])) for row in rows]


def of_records(db: Session, kind: str, record_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[tuple[str, str, Spent]]]:
    """For each run, evaluation or edit: what it used, by provider and model, most requests first."""
    found: dict[uuid.UUID, list[tuple[str, str, Spent]]] = {record_id: [] for record_id in record_ids}
    if not record_ids:
        return found
    rows = db.execute(
        select(UsageLine.record_id, UsageLine.provider, UsageLine.model, *_SUMS)
        .where(UsageLine.kind == kind, UsageLine.record_id.in_(record_ids))
        .group_by(UsageLine.record_id, UsageLine.provider, UsageLine.model)
    ).all()
    for row in rows:
        found[row[0]].append((row[1], row[2], _spent(row[3:])))
    for lines in found.values():
        lines.sort(key=lambda line: (-line[2].requests, line[0], line[1]))
    return found


def total(lines: Iterable[Spent]) -> Spent:
    """Several totals as one."""
    out = Spent()
    for s in lines:
        out = Spent(
            out.requests + s.requests,
            out.prompt_tokens + s.prompt_tokens,
            out.completion_tokens + s.completion_tokens,
            out.cost + s.cost,
            out.unpriced + s.unpriced,
            out.unreported + s.unreported,
        )
    return out


def limit_of(db: Session, workspace_id: uuid.UUID) -> Decimal | None:
    """The workspace's monthly limit, or None when it has none."""
    held = db.get(WorkspaceCostSettings, workspace_id)
    return Decimal(held.monthly_limit) if held is not None and held.monthly_limit is not None else None


def ceiling_of(db: Session, workspace_id: uuid.UUID) -> Decimal | None:
    """The highest the workspace's limit may be set, or None when it has no ceiling (docs/product/R15.md)."""
    held = db.get(WorkspaceCostSettings, workspace_id)
    return Decimal(held.ceiling) if held is not None and held.ceiling is not None else None


def set_limit(
    db: Session, workspace_id: uuid.UUID, limit: object | None, by: uuid.UUID | None, at: datetime
) -> Decimal | None:
    """Set the workspace's monthly limit, or remove it with None. Raises `CostError` for one that is not an
    amount, and for one above the workspace's ceiling or no limit when it has a ceiling."""
    value = amount(limit, "A monthly limit") if limit is not None else None
    ceiling = ceiling_of(db, workspace_id)
    if ceiling is not None and (value is None or value > ceiling):
        raise CostError(
            f"This workspace's limit can be at most {said(ceiling)}, and cannot be removed. "
            "Whoever runs this installation can raise that."
        )
    held = db.get(WorkspaceCostSettings, workspace_id)
    if held is None:
        held = WorkspaceCostSettings(workspace_id=workspace_id, changed_at=at)
        db.add(held)
    held.monthly_limit, held.changed_by, held.changed_at = value, by, at
    db.flush()
    return value


def set_ceiling(db: Session, workspace_id: uuid.UUID, ceiling: object | None, at: datetime) -> Decimal | None:
    """Set the workspace's ceiling, or remove it with None; only whoever runs the installation does. A limit
    above the ceiling, or no limit, becomes the ceiling. Raises `CostError` for one that is not an amount."""
    value = amount(ceiling, "A ceiling") if ceiling is not None else None
    held = db.get(WorkspaceCostSettings, workspace_id)
    if held is None:
        held = WorkspaceCostSettings(workspace_id=workspace_id, changed_at=at)
        db.add(held)
    if value is not None and (held.monthly_limit is None or Decimal(held.monthly_limit) > value):
        held.monthly_limit, held.changed_by, held.changed_at = value, None, at
    held.ceiling = value
    db.flush()
    return value


@dataclass(frozen=True)
class Refusal:
    """Why work that asks a model may not go on, as one word and a sentence."""

    code: str
    reason: str


def refusal(
    db: Session, workspace_id: uuid.UUID, at: datetime, models: Iterable[Mapping[str, str]] = (), currency: str = ""
) -> Refusal | None:
    """Whether the workspace's limit stops work that asks a model now; None when it does not.

    `models` are the provider and model of each model the work would ask.
    With no limit nothing is refused. With one: refused when the month's cost
    has reached it, and when a model has no price, since its cost could not be
    counted against the limit.
    """
    limit = limit_of(db, workspace_id)
    if limit is None:
        return None
    unit = f" {currency}" if currency else ""
    start, end = month_of(at)
    so_far = spent(db, workspace_id, start, end)
    if so_far.cost >= limit:
        return Refusal(
            "cost_limit_reached",
            f"This workspace's limit for the month is {said(limit)}{unit}, and {said(so_far.cost)}{unit} has been "
            "spent. An owner can raise it; it starts again on the first of next month, by UTC.",
        )
    unpriced = sorted(
        {f"{m['provider']} {m['model']}" for m in models if price_at(db, m["provider"], m["model"], at) is None}
    )
    if unpriced:
        return Refusal(
            "model_has_no_price",
            f"This workspace has a monthly limit, and no price is set for {', '.join(unpriced)}, so what it "
            "costs could not be counted against the limit. Whoever runs this installation sets prices.",
        )
    return None
