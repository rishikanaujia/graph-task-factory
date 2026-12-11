"""A column's role, decided by fixed rules from its type, profile and values."""

from __future__ import annotations

import pytest

from graph_task_factory.engine.graph.roles import Role, decide_role, named_like_a_key
from graph_task_factory.engine.models import ColumnInfo, ColumnProfile, DataType


def col(name: str = "c", data_type: DataType = DataType.TEXT, native: str = "varchar") -> ColumnInfo:
    return ColumnInfo(name=name, data_type=data_type, native_type=native, nullable=True, position=1)


def prof(distinct: int, non_null: int = 1000, avg: float | None = 10.0, sampled: bool = False) -> ColumnProfile:
    return ColumnProfile(
        column="c",
        rows=non_null,
        non_null=non_null,
        distinct=distinct,
        max_length=20,
        avg_length=avg,
        sampled=sampled,
    )


def test_few_distinct_text_values_are_a_category() -> None:
    """Fifty distinct values is still a category; fifty-one is a name."""
    assert decide_role(col(), prof(50)).role is Role.CATEGORY
    assert decide_role(col(), prof(51)).role is Role.NAME


def test_long_text_is_free_text() -> None:
    """Values averaging more than 120 characters are what people typed, not lookup values."""
    assert decide_role(col(), prof(900, avg=121)).role is Role.FREE_TEXT
    assert decide_role(col(), prof(900, avg=120)).role is Role.NAME


def test_a_column_with_no_values_is_empty() -> None:
    """No non-null value read; the reason says when that was only a sample."""
    decision = decide_role(col(), prof(0, non_null=0, sampled=True))
    assert decision.role is Role.EMPTY and "sample" in decision.reason


@pytest.mark.parametrize("name", ["customer_id", "ID", "FCLT_BUILDING_KEY", "row_uuid", "order_id"])
def test_a_column_named_like_a_key_is_an_identifier(name: str) -> None:
    """Whatever its values, a name ending in id, key, uuid or guid is a key."""
    assert named_like_a_key(name)
    assert decide_role(col(name), prof(5)).role is Role.IDENTIFIER
    assert decide_role(col(name, DataType.INTEGER, "int"), prof(5)).role is Role.IDENTIFIER


@pytest.mark.parametrize("name", ["paid", "monkey", "valid", "identity_status", "key_account_manager"])
def test_a_name_that_only_contains_those_letters_is_not_a_key(name: str) -> None:
    """`paid` ends in 'id' but is not a key; the word must stand alone at the end."""
    assert not named_like_a_key(name)


def test_numbers_are_measures_unless_they_are_keys() -> None:
    """A whole number that is nearly unique is a key; any other number is a measure."""
    assert decide_role(col("amount", DataType.NUMBER, "decimal"), prof(999)).role is Role.MEASURE
    assert decide_role(col("qty", DataType.INTEGER, "int"), prof(40)).role is Role.MEASURE
    assert decide_role(col("seq", DataType.INTEGER, "int"), prof(1000)).role is Role.IDENTIFIER
    assert decide_role(col("ratio", DataType.NUMBER, "float"), prof(1000)).role is Role.MEASURE


def test_a_number_with_two_values_is_a_flag_not_an_amount() -> None:
    """A 0/1 column where the database has no true-or-false type is a category, so it is never totalled; with
    three values it is an amount again. A key with two values is still a key."""
    for kind, native in ((DataType.INTEGER, "integer"), (DataType.NUMBER, "decimal")):
        decision = decide_role(col("is_open", kind, native), prof(2))
        assert decision.role is Role.CATEGORY
        assert decision.reason == "a number with 2 distinct values: a flag or a code, not an amount"
        assert decide_role(col("is_open", kind, native), prof(1)).role is Role.CATEGORY
        assert decide_role(col("qty", kind, native), prof(3)).role is Role.MEASURE
    assert decide_role(col("store_id", DataType.INTEGER, "int"), prof(2)).role is Role.IDENTIFIER


def test_types_decide_dates_booleans_and_what_has_no_values() -> None:
    """A date type is a date; a boolean is a category; binary and other types hold nothing to look up."""
    assert decide_role(col(data_type=DataType.DATE, native="date"), prof(300)).role is Role.DATE
    assert decide_role(col(data_type=DataType.DATETIME, native="timestamp"), prof(300)).role is Role.DATE
    assert decide_role(col(data_type=DataType.BOOLEAN, native="tinyint(1)"), prof(2)).role is Role.CATEGORY
    assert decide_role(col(data_type=DataType.BINARY, native="blob"), None).role is Role.OTHER
    assert decide_role(col(data_type=DataType.OTHER, native="json"), prof(5)).role is Role.OTHER


def test_a_column_that_was_not_profiled_says_so() -> None:
    """With no profile there is nothing to decide from."""
    assert decide_role(col(), None).role is Role.UNPROFILED


def test_dates_written_as_text_are_dates() -> None:
    """Text that reads as dates, in the forms warehouses store them, even when there is one value."""
    for values in (
        ["23-DEC-21"],
        ["2024-03-20", "2024-03-21"],
        ["03/09/2024", "4/9/24"],
        ["20240320", "20240321"],
    ):
        assert decide_role(col(), prof(len(values)), values).role is Role.DATE
    assert decide_role(col(), prof(3), ["2012SU", "2014FA", "2022FA"]).role is Role.CATEGORY


def test_numbers_written_as_text_are_not_categories() -> None:
    """The design's rule: a column of years or numeric codes stored as text is not indexed."""
    values = [str(2000 + i) for i in range(12)]
    decision = decide_role(col(), prof(12), values)
    assert decision.role is Role.MEASURE and decision.reason == "numbers stored as text"
    # A code with a letter in it is not a number.
    assert decide_role(col(), prof(6), ["18", "8", "21A", "6", "14", "21M"]).role is Role.CATEGORY


def test_nearly_unique_codes_are_identifiers_but_nearly_unique_names_are_names() -> None:
    """Unbroken tokens with digits are keys; words with spaces are names, however unique."""
    codes = [f"P-{i:05d}" for i in range(100)]
    names = [f"Person Number {i}" for i in range(100)]
    assert decide_role(col(), prof(1000), codes).role is Role.IDENTIFIER
    assert decide_role(col(), prof(1000), names).role is Role.NAME
    # The same codes in a column where they repeat are a name-like list, not a key.
    assert decide_role(col(), prof(100, non_null=5000), codes).role is Role.NAME
