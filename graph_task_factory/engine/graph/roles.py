"""What part a column plays, decided by fixed rules from its profile.

A column's role says whether its values are worth indexing as things a question
might name (docs/DESIGN.md, "Column roles"). No model is asked. Every threshold
here is a starting value: a guess to be replaced once builds on real databases
are measured.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from graph_task_factory.engine.models import ColumnInfo, ColumnProfile, DataType


class Role(StrEnum):
    CATEGORY = "category"  # a handful of codes or labels: every value is indexed
    NAME = "name"  # many short values that name things: indexed up to a cap
    IDENTIFIER = "identifier"  # a key: says which row, not what it is
    FREE_TEXT = "free_text"  # what people typed: not lookup values
    MEASURE = "measure"  # a quantity
    DATE = "date"
    EMPTY = "empty"  # no value in any row read
    OTHER = "other"  # a type with no values to look up (binary, JSON, ...)
    UNPROFILED = "unprofiled"  # the build's query cap was reached first


# Roles whose values are indexed.
INDEXED_ROLES = frozenset({Role.CATEGORY, Role.NAME})

# A numeric column with at most this many distinct values is a flag or a code, not an amount: 0 and 1 for
# true and false, where the database has no such type (SQLite always, MySQL's TINYINT(1) often). Totalled,
# it answers nothing anybody asks. An amount that holds only two values in the rows read is lost with it;
# that is the safer mistake (docs/product/R13.md).
FLAG_MAX_DISTINCT = 2
# A text column with at most this many distinct values is a category.
CATEGORY_MAX_DISTINCT = 50
# A text column whose values average more than this many characters is free text.
FREE_TEXT_AVG_LENGTH = 120
# Share of non-null values that must be distinct for a column to count as nearly unique.
NEARLY_UNIQUE = 0.95
# Share of the values looked at that must have a shape (date, number, code) for
# the column to be treated as that shape.
SHAPE_SHARE = 0.8
# Too few values to judge a shape or near-uniqueness from.
MIN_VALUES = 5

_KEY_NAME = re.compile(r"(^|[^a-z0-9])(id|key|uuid|guid)$", re.I)
# The digits after a point are matched only after the point: written as `\d+\.?\d*`, a long run of digits
# that is not a number was tried every way of splitting it in two, and a value of a megabyte took an hour.
_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
# No value longer than this is looked at to decide a column's shape: none is kept in the graph either.
LONGEST_LOOKED_AT = 200
# Dates as text, in the forms warehouses commonly store: 2024-03-20, 20/03/2024,
# 20-MAR-24, 2024-03-20 10:00:00, 20240320.
_DATE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?"
    r"|\d{1,2}/\d{1,2}/\d{2,4}"
    r"|\d{1,2}-[A-Za-z]{3}-\d{2,4}"
    r"|(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01]))$"
)
# A code: one unbroken token with a digit in it (A1B2-0042, 934436554).
_CODE = re.compile(r"^(?=\S*\d)\S+$")


@dataclass(frozen=True)
class RoleDecision:
    role: Role
    # Why, in words a person can read on the graph screen.
    reason: str


def named_like_a_key(column: str) -> bool:
    return bool(_KEY_NAME.search(column))


def _share(values: list[str], pattern: re.Pattern[str], at_least: int = MIN_VALUES) -> float:
    present = [v.strip() for v in values if v and v.strip() and len(v) <= LONGEST_LOOKED_AT]
    if len(present) < at_least:
        return 0.0
    return sum(1 for v in present if pattern.match(v)) / len(present)


def decide_role(column: ColumnInfo, profile: ColumnProfile | None, values: list[str] | None = None) -> RoleDecision:
    """The role of a column.

    `profile` is None for a column that was not profiled. `values` is whatever
    values of the column were read (distinct values or a sample); without them
    a text column cannot be recognised as dates, numbers or codes written as
    text, and is judged on its profile alone.
    """
    kind = column.data_type
    if kind in (DataType.BINARY, DataType.OTHER):
        return RoleDecision(Role.OTHER, f"type {column.native_type or kind.value} has no values to look up")
    if profile is None:
        return RoleDecision(Role.UNPROFILED, "not profiled")
    if profile.non_null == 0:
        return RoleDecision(Role.EMPTY, "no value in any row" + (" of the sample" if profile.sampled else ""))
    if kind in (DataType.DATE, DataType.DATETIME):
        return RoleDecision(Role.DATE, "a date type")
    if kind is DataType.BOOLEAN:
        return RoleDecision(Role.CATEGORY, "a true-or-false column")
    nearly_unique = profile.non_null >= MIN_VALUES and profile.distinct / profile.non_null >= NEARLY_UNIQUE
    if kind in (DataType.INTEGER, DataType.NUMBER):
        if named_like_a_key(column.name):
            return RoleDecision(Role.IDENTIFIER, "named like a key")
        if kind is DataType.INTEGER and nearly_unique:
            return RoleDecision(Role.IDENTIFIER, "a whole number that is unique or nearly so")
        if profile.distinct <= FLAG_MAX_DISTINCT:
            values = f"{profile.distinct} distinct value{'s' if profile.distinct != 1 else ''}"
            return RoleDecision(Role.CATEGORY, f"a number with {values}: a flag or a code, not an amount")
        return RoleDecision(Role.MEASURE, "a number")

    # Text from here on.
    if named_like_a_key(column.name):
        return RoleDecision(Role.IDENTIFIER, "named like a key")
    if profile.avg_length is not None and profile.avg_length > FREE_TEXT_AVG_LENGTH:
        return RoleDecision(Role.FREE_TEXT, f"values average {profile.avg_length:.0f} characters")
    if values:
        # One value is enough for a date: a load-date column often holds a single
        # day, and nothing else is written that way.
        if _share(values, _DATE, at_least=1) >= SHAPE_SHARE:
            return RoleDecision(Role.DATE, "text that reads as dates")
        if nearly_unique and _share(values, _CODE) >= SHAPE_SHARE:
            return RoleDecision(Role.IDENTIFIER, "nearly unique codes")
        if _share(values, _NUMBER) >= SHAPE_SHARE:
            # The design's rule: numbers stored as text are not categories. A
            # year or a numeric code is lost to it; the build report counts
            # these so the rule can be judged on real data.
            return RoleDecision(Role.MEASURE, "numbers stored as text")
    if profile.distinct <= CATEGORY_MAX_DISTINCT:
        return RoleDecision(Role.CATEGORY, f"{profile.distinct} distinct values")
    return RoleDecision(Role.NAME, f"{profile.distinct:,} distinct values")
