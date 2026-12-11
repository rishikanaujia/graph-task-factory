"""What model work cost: lines costed at the price in force, a month's cost, and a limit that fails closed."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from graph_task_factory.dal import cost
from graph_task_factory.dal.cost import CostError, Spent
from graph_task_factory.dal.models import ModelPrice, UsageLine, Workspace

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CONNECTION, RUN = uuid.UUID(int=1), uuid.UUID(int=2)


@dataclass(frozen=True)
class Used:
    provider: str
    model: str
    requests: int = 1
    prompt_tokens: int = 0
    completion_tokens: int = 0
    unreported: int = 0


def later(**by: int) -> datetime:
    return NOW + timedelta(**by)


@pytest.fixture
def workspace(db: Session) -> Workspace:
    made = Workspace(name="Analytics", created_at=NOW)
    db.add(made)
    db.commit()
    return made


def used(
    db: Session, workspace: Workspace, *what: Used, at: datetime = NOW, kind: str = "run", record: uuid.UUID = RUN
):  # noqa: ANN201
    found = {"workspace_id": workspace.id, "connection_id": CONNECTION, "kind": kind, "record_id": record}
    return cost.record(db, **found, used=what, at=at)


def test_a_line_is_costed_at_the_price_in_force_and_keeps_it_when_the_price_changes(
    db: Session, workspace: Workspace
) -> None:
    """A million tokens sent and half a million received at 2.50 and 10: 7.50. A new price costs later work
    and changes nothing already written."""
    cost.set_price(db, "litellm", "big", "2.50", "10", "admin command", later(hours=-1))
    (first,) = used(db, workspace, Used("litellm", "big", 3, 1_000_000, 500_000))
    assert (first.cost, first.price_sent, first.price_received) == (Decimal("7.5"), Decimal("2.5"), Decimal("10"))
    cost.set_price(db, "litellm", "big", "5", "20", "admin command", later(hours=1))
    (second,) = used(db, workspace, Used("litellm", "big", 1, 1_000_000, 500_000), at=later(hours=2))
    assert second.cost == Decimal("15")
    db.refresh(first)
    assert (first.cost, first.price_sent) == (Decimal("7.5"), Decimal("2.5"))
    assert cost.price_at(db, "litellm", "big", NOW).sent == Decimal("2.5")
    assert cost.price_at(db, "litellm", "big", later(hours=-2)) is None, "a price is of no use before it began"
    assert [(p.model, p.sent) for p in cost.prices(db, later(hours=3))] == [("big", Decimal("5"))]


def test_a_model_with_no_price_has_no_cost_and_never_a_cost_of_nothing(db: Session, workspace: Workspace) -> None:
    """Its tokens are recorded and its cost is none. A price of zero, set on purpose, costs nothing. A total
    says how many requests are not in it."""
    cost.set_price(db, "ollama", "free", "0", "0", "admin command", later(hours=-1))
    unknown, free = used(db, workspace, Used("ollama", "small", 4, 800, 80), Used("ollama", "free", 2, 500, 50))
    assert (unknown.cost, unknown.price_sent, unknown.prompt_tokens) == (None, None, 800)
    assert (free.cost, free.price_sent) == (Decimal("0"), Decimal("0"))
    month = cost.spent(db, workspace.id, *cost.month_of(NOW))
    assert month == Spent(requests=6, prompt_tokens=1300, completion_tokens=130, cost=Decimal("0"), unpriced=4)
    assert not month.complete
    assert used(db, workspace, Used("ollama", "small", 0)) == [], "a model asked nothing adds no line"


def test_requests_with_no_token_count_are_counted_and_are_in_no_cost(db: Session, workspace: Workspace) -> None:
    """Three requests, one unreported: the cost is of the tokens that were counted, and the total says so."""
    cost.set_price(db, "litellm", "big", "1", "1", "admin command", later(hours=-1))
    used(db, workspace, Used("litellm", "big", 3, 2_000_000, 0, unreported=1))
    month = cost.spent(db, workspace.id, *cost.month_of(NOW))
    assert (month.cost, month.unreported, month.unpriced, month.complete) == (Decimal("2"), 1, 0, False)


def test_a_months_cost_is_its_lines_by_utc_month_and_is_grouped_by_kind_model_and_record(
    db: Session, workspace: Workspace
) -> None:
    """A line a second before the month began and one a second after it ended are not this month's."""
    cost.set_price(db, "litellm", "big", "1", "0", "admin command", datetime(2026, 1, 1, tzinfo=UTC))
    start, end = cost.month_of(NOW)
    assert (start, end) == (datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    assert cost.month_of(datetime(2026, 12, 1, 0, 30, tzinfo=UTC).astimezone())[0] == start
    evaluation = uuid.UUID(int=3)
    used(db, workspace, Used("litellm", "big", 1, 1_000_000), at=start - timedelta(seconds=1))
    used(db, workspace, Used("litellm", "big", 2, 2_000_000), at=start)
    used(
        db,
        workspace,
        Used("litellm", "big", 1, 3_000_000),
        at=end - timedelta(seconds=1),
        kind="evaluation",
        record=evaluation,
    )
    used(db, workspace, Used("litellm", "big", 1, 9_000_000), at=end)
    assert cost.spent(db, workspace.id, start, end).cost == Decimal("5")
    by_kind = cost.by(db, workspace.id, start, end, UsageLine.kind)
    assert [(key, s.cost) for key, s in by_kind] == [(("evaluation",), Decimal("3")), (("run",), Decimal("2"))]
    by_model = cost.by(db, workspace.id, start, end, UsageLine.provider, UsageLine.model)
    assert [(key, s.requests) for key, s in by_model] == [(("litellm", "big"), 3)]
    records = cost.of_records(db, "run", [RUN, uuid.UUID(int=9)])
    assert [(p, m, s.requests) for p, m, s in records[RUN]] == [("litellm", "big", 4)] and records[
        uuid.UUID(int=9)
    ] == []
    assert cost.total([s for _, s in by_kind]).cost == Decimal("5")
    other = Workspace(name="Elsewhere", created_at=NOW)
    db.add(other)
    db.flush()
    assert cost.spent(db, other.id, start, end) == Spent()


def test_the_database_refuses_to_change_or_remove_a_line_or_a_price(db: Session, workspace: Workspace) -> None:
    """What was spent, and what it was costed at, is added to and never altered."""
    cost.set_price(db, "litellm", "big", "1", "1", "admin command", later(hours=-1))
    used(db, workspace, Used("litellm", "big", 1, 10, 10))
    db.commit()
    for statement in (
        update(UsageLine).values(cost=0),
        delete(UsageLine),
        text("TRUNCATE usage_lines"),
        update(ModelPrice).values(sent=0),
        delete(ModelPrice),
    ):
        with pytest.raises(DBAPIError, match="cannot be changed"):
            db.execute(statement)
        db.rollback()
    assert db.query(UsageLine).count() == 1 and db.query(ModelPrice).count() == 1


@pytest.mark.parametrize(
    ("sent", "received", "said"),
    [
        ("-1", "1", "cannot be negative"),
        ("cheap", "1", "must be a number"),
        ("1", "NaN", "cannot be negative"),
        ("1e12", "1", "too large"),
    ],
)
def test_a_price_that_is_not_an_amount_is_refused(db: Session, sent: str, received: str, said: str) -> None:
    """Negative, not a number, not finite, or beyond any price: refused, and nothing is kept."""
    with pytest.raises(CostError, match=said):
        cost.set_price(db, "litellm", "big", sent, received, "admin command", NOW)
    with pytest.raises(CostError, match="a provider and a model"):
        cost.set_price(db, "litellm", " ", "1", "1", "admin command", NOW)
    assert db.query(ModelPrice).count() == 0


def test_with_no_limit_nothing_is_refused_and_with_one_work_is_refused_once_it_is_reached(
    db: Session, workspace: Workspace
) -> None:
    """Under the limit: no refusal. At it: refused, saying the limit and what was spent. Next month: not."""
    cost.set_price(db, "litellm", "big", "1", "0", "admin command", later(days=-30))
    big = [{"provider": "litellm", "model": "big"}]
    used(db, workspace, Used("litellm", "big", 1, 4_000_000))
    assert cost.limit_of(db, workspace.id) is None and cost.refusal(db, workspace.id, NOW, big) is None
    assert cost.set_limit(db, workspace.id, "5", None, NOW) == Decimal("5")
    assert cost.refusal(db, workspace.id, NOW, big, "USD") is None
    used(db, workspace, Used("litellm", "big", 1, 1_000_000))
    refused = cost.refusal(db, workspace.id, NOW, big, "USD")
    assert refused.code == "cost_limit_reached"
    assert "limit for the month is 5.00 USD, and 5.00 USD has been spent" in refused.reason
    assert cost.refusal(db, workspace.id, datetime(2027, 1, 1, tzinfo=UTC), big) is None, (
        "a new month starts at nothing"
    )
    assert cost.set_limit(db, workspace.id, None, None, later(minutes=1)) is None
    assert cost.refusal(db, workspace.id, NOW, big) is None
    with pytest.raises(CostError, match="A monthly limit cannot be negative"):
        cost.set_limit(db, workspace.id, "-1", None, NOW)


def test_a_limit_fails_closed_for_a_model_whose_cost_could_not_be_counted(db: Session, workspace: Workspace) -> None:
    """With a limit, work that would ask a model with no price is refused, naming it. With no limit it is not;
    and a price of zero is a price."""
    small = [{"provider": "ollama", "model": "small"}, {"provider": "ollama", "model": "small"}]
    assert cost.refusal(db, workspace.id, NOW, small) is None
    cost.set_limit(db, workspace.id, "10", None, NOW)
    refused = cost.refusal(db, workspace.id, NOW, small)
    assert refused.code == "model_has_no_price" and "no price is set for ollama small, so" in refused.reason
    cost.set_price(db, "ollama", "small", "0", "0", "admin command", later(minutes=-1))
    assert cost.refusal(db, workspace.id, NOW, small) is None


def test_an_amount_is_said_with_two_places_and_no_more_than_it_needs() -> None:
    """2.5 is 2.50; a fraction of a cent keeps its places; nothing is 0.00."""
    assert [cost.said(Decimal(v)) for v in ("2.5", "10", "0.004125", "0", "1234.100000")] == [
        "2.50",
        "10.00",
        "0.004125",
        "0.00",
        "1234.10",
    ]
