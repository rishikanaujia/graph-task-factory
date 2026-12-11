"""Profiling columns, reading distinct values, sampling and checksums, on SQLite."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import ConnectorError
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType


def test_a_profile_counts_values_distinct_values_and_lengths(people_settings: ConnectionSettings) -> None:
    """One query profiles several columns: rows, non-null, distinct, longest and average length."""
    with connect(people_settings) as connector:
        connector.read_schema()
        before = connector.queries_sent
        profiles = {p.column: p for p in connector.profile_table("people", ["segment", "unused", "full_name"])}
        assert connector.queries_sent - before == 1
    seg, unused, name = profiles["segment"], profiles["unused"], profiles["full_name"]
    assert (seg.rows, seg.non_null, seg.distinct, seg.max_length, seg.avg_length) == (120, 120, 4, 3, 3.0)
    assert (unused.non_null, unused.distinct, unused.max_length, unused.avg_length) == (0, 0, None, None)
    assert name.distinct == 120 and name.unique and not seg.unique and not unused.unique
    assert not seg.sampled


def test_a_sampled_profile_says_so(people_settings: ConnectionSettings) -> None:
    """With a sample of 10 rows, counts are of those rows and the profile is marked sampled."""
    with connect(people_settings) as connector:
        (profile,) = connector.profile_table("people", ["segment"], sample_rows=10)
        (whole,) = connector.profile_table("teams", ["team_cd"], sample_rows=10)
    assert (profile.rows, profile.sampled) == (10, True)
    # A table smaller than the sample was read whole, so it is not a sample.
    assert (whole.rows, whole.sampled) == (3, False)


def test_distinct_values_come_most_frequent_first_with_their_rows(
    people_settings: ConnectionSettings,
) -> None:
    """Each stored spelling is its own value: 'West' and 'WEST' are not merged."""
    with connect(people_settings) as connector:
        found = connector.distinct_values("people", "region", limit=10)
    assert {v.value: v.rows for v in found.values} == {
        "West": 24,
        "East": 24,
        "North": 24,
        "South": 24,
        "WEST": 24,
    }
    assert not found.truncated and not found.sampled


def test_distinct_values_stop_at_the_limit_and_say_there_are_more(
    people_settings: ConnectionSettings,
) -> None:
    """Asked for 3 of 4 segments: three come back and the result is marked truncated."""
    with connect(people_settings) as connector:
        found = connector.distinct_values("people", "segment", limit=3)
        exact = connector.distinct_values("people", "segment", limit=4)
        none = connector.distinct_values("people", "unused", limit=5)
    assert len(found.values) == 3 and found.truncated
    assert len(exact.values) == 4 and not exact.truncated
    assert none.values == () and not none.truncated


def test_distinct_values_of_a_number_column_are_text(people_settings: ConnectionSettings) -> None:
    """Values are returned as text whatever the column's type."""
    with connect(people_settings) as connector:
        found = connector.distinct_values("people", "person_id", limit=2)
    assert all(isinstance(v.value, str) for v in found.values)


def test_sample_values_returns_non_null_values(people_settings: ConnectionSettings) -> None:
    """Up to the limit, never a null."""
    with connect(people_settings) as connector:
        assert len(connector.sample_values("people", "email", 7)) == 7
        assert connector.sample_values("people", "unused", 7) == []


def test_a_checksum_changes_when_a_value_changes_and_not_otherwise(people_path: Path) -> None:
    """The same contents give the same checksum; one changed cell gives another."""
    settings = ConnectionSettings(type=DatabaseType.SQLITE, database=str(people_path))
    with connect(settings) as connector:
        first, again = connector.checksum_table("teams"), connector.checksum_table("teams")
    conn = sqlite3.connect(people_path)
    conn.execute("UPDATE teams SET team_name = 'Alfa' WHERE team_cd = 'A'")
    conn.commit()
    conn.close()
    with connect(settings) as connector:
        changed = connector.checksum_table("teams")
    assert first == again and changed != first


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.profile_table("people", ["no_such_column"]),
        lambda c: c.profile_table("no_such_table", ["x"]),
        lambda c: c.distinct_values("people", 'region" FROM people; --', 5),
        lambda c: c.sample_values("people); DROP TABLE people; --", "region", 5),
        lambda c: c.checksum_table("nope"),
    ],
)
def test_a_name_the_database_did_not_give_is_refused_before_any_query(
    people_settings: ConnectionSettings, call: object
) -> None:
    """A table or column name is never taken on trust: unknown ones send nothing to the database."""
    with connect(people_settings) as connector:
        connector.read_schema()
        before = connector.queries_sent
        with pytest.raises(ConnectorError, match="No (table or view|column) named"):
            call(connector)  # type: ignore[operator]
        assert connector.queries_sent == before


def test_queries_are_counted(people_settings: ConnectionSettings) -> None:
    """Every statement sent to the source is counted, so a build can keep to its cap."""
    with connect(people_settings) as connector:
        assert connector.queries_sent == 0
        connector.read_schema()
        after_schema = connector.queries_sent
        connector.count_rows("teams")
        assert connector.queries_sent == after_schema + 1
