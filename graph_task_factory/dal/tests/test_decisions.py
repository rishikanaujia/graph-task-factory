"""People's decisions about a graph: one for each join and column, and how many are not yet in the graph."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from graph_task_factory.dal import decisions
from graph_task_factory.dal.models import Connection, JoinDecision, Workspace

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
A, B, C = ("orders", "customer_id"), ("customers", "customer_id"), ("orders", "status")


@pytest.fixture
def connection(db: Session) -> Connection:
    workspace = Workspace(name="Analytics", created_at=NOW)
    db.add(workspace)
    db.flush()
    made = Connection(
        workspace_id=workspace.id,
        name="Warehouse",
        type="postgresql",
        host="db.example.com",
        port=5432,
        database="shop",
        account="reader",
        sealed_password=b"sealed",
        key_fingerprint="0123456789abcdef",
        created_at=NOW,
        changed_at=NOW,
    )
    db.add(made)
    db.commit()
    return made


def test_a_snapshot_holds_every_decision_sorted_and_is_the_same_for_the_same_decisions(
    db: Session, connection: Connection
) -> None:
    """Joins with their columns in stored order, columns, and notes with their author; empty when nothing is decided."""
    assert decisions.snapshot(db, connection.id) == {"joins": [], "columns": [], "descriptions": [], "notes": []}
    decisions.decide_join(db, connection.id, A, B, "rejected", None, NOW)
    decisions.decide_join(db, connection.id, C, B, "added", None, NOW)
    decisions.decide_column(db, connection.id, C, "excluded", None, NOW)
    decisions.write_note(
        db, connection.id, "orders", "", "  One row for each order line.  ", None, "ada@example.com", NOW
    )
    decisions.write_note(db, connection.id, "orders", "status", "Four values.", None, "", NOW)
    decisions.decide_description(db, connection.id, "regions", "region_cd", "region_name", "rejected", None, NOW)
    decisions.decide_description(db, connection.id, "regions", "region_cd", "country", "rejected", None, NOW)
    decisions.decide_description(db, connection.id, "regions", "region_cd", "country", None, None, NOW)
    with pytest.raises(ValueError):
        decisions.decide_description(db, connection.id, "regions", "region_cd", "region_name", "confirmed", None, NOW)
    taken = decisions.snapshot(db, connection.id)
    assert taken == {
        "joins": [
            ["customers", "customer_id", "orders", "customer_id", "rejected"],
            ["customers", "customer_id", "orders", "status", "added"],
        ],
        "columns": [["orders", "status", "excluded"]],
        "descriptions": [["regions", "region_cd", "region_name", "rejected"]],
        "notes": [
            ["orders", "", "One row for each order line.", "ada@example.com"],
            ["orders", "status", "Four values.", ""],
        ],
    }
    assert decisions.snapshots(db, [connection.id]) == {connection.id: taken} and decisions.snapshots(db, []) == {}


def test_a_join_or_a_column_has_one_decision_and_the_latest_holds(db: Session, connection: Connection) -> None:
    """Deciding again replaces; the pair is the same whichever way round; withdrawing removes; a note is cleared by an
    empty text."""
    decisions.decide_join(db, connection.id, A, B, "confirmed", None, NOW)
    decisions.decide_join(db, connection.id, B, A, "rejected", None, NOW)
    decisions.decide_column(db, connection.id, C, "excluded", None, NOW)
    decisions.decide_column(db, connection.id, C, "marked", None, NOW)
    decisions.write_note(db, connection.id, "orders", "", "First.", None, "", NOW)
    decisions.write_note(db, connection.id, "orders", "", "Second.", None, "", NOW)
    taken = decisions.snapshot(db, connection.id)
    assert [j[-1] for j in taken["joins"]] == ["rejected"]
    assert taken["columns"] == [["orders", "status", "marked"]] and taken["notes"][0][2] == "Second."

    decisions.decide_join(db, connection.id, A, B, None, None, NOW)
    decisions.decide_column(db, connection.id, C, None, None, NOW)
    decisions.write_note(db, connection.id, "orders", "", "  ", None, "", NOW)
    assert decisions.snapshot(db, connection.id) == {"joins": [], "columns": [], "descriptions": [], "notes": []}
    for bad in (
        lambda: decisions.decide_join(db, connection.id, A, B, "maybe", None, NOW),
        lambda: decisions.decide_column(db, connection.id, C, "hidden", None, NOW),
    ):
        with pytest.raises(ValueError, match="Not a decision"):
            bad()


def test_the_database_refuses_a_decision_that_is_not_one(db: Session, connection: Connection) -> None:
    """Whatever the code does, a join's decision is confirmed, rejected or added."""
    db.add(
        JoinDecision(
            connection_id=connection.id,
            a_table="a",
            a_column="x",
            b_table="b",
            b_column="y",
            decision="perhaps",
            decided_at=NOW,
        )
    )
    with pytest.raises(IntegrityError, match="ck_join_decisions_decision"):
        db.commit()
    db.rollback()


def test_what_waits_is_what_differs_from_what_the_graph_was_built_with(db: Session, connection: Connection) -> None:
    """Made, changed and withdrawn since the build each count once; an author's name alone does not."""
    decisions.decide_join(db, connection.id, A, B, "rejected", None, NOW)
    decisions.decide_column(db, connection.id, C, "excluded", None, NOW)
    decisions.write_note(db, connection.id, "orders", "", "A note.", None, "ada@example.com", NOW)
    built_with = decisions.snapshot(db, connection.id)
    assert decisions.waiting(built_with, None) == 3, "with no graph, every decision is still to be applied"
    assert decisions.waiting(built_with, {}) == 3, "a graph built before decisions were kept applied none"
    assert decisions.waiting(built_with, built_with) == 0

    decisions.decide_join(db, connection.id, A, B, "confirmed", None, NOW)  # changed
    decisions.decide_column(db, connection.id, C, None, None, NOW)  # withdrawn
    decisions.decide_column(db, connection.id, B, "marked", None, NOW)  # made
    decisions.write_note(db, connection.id, "orders", "", "A note.", None, "someone.else@example.com", NOW)  # same text
    assert decisions.waiting(decisions.snapshot(db, connection.id), built_with) == 3
    decisions.write_note(db, connection.id, "orders", "", "A different note.", None, "", NOW)
    assert decisions.waiting(decisions.snapshot(db, connection.id), built_with) == 4
