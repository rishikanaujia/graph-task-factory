"""The one rule for saying whether two query results are the same.

Used by validation (is the result stable, does removing a clause change it,
did a solver reach it) and by evaluation (did a model solve the task), so that
"the same result" means the same thing everywhere (VAL-16).

The rule:

- column names are ignored: a solver may call its columns anything;
- columns are matched in order;
- rows are compared as a collection without regard to order. A task that asks
  for "the top five" is answered by which five, and the order two equal-ranked
  rows come back in is the database's choice;
- numbers are compared after rounding to six decimal places, so 0.1 + 0.2 and
  0.3 are equal and a whole number equals the same number as a decimal;
- text is compared exactly, including its case and spaces;
- a missing value equals only a missing value.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time
from decimal import Decimal
from itertools import permutations

from graph_task_factory.engine.models import QueryResult

# Decimal places numbers are rounded to before comparing.
PLACES = 6


def normalise(value: object) -> object:
    """A value in the form it is compared in."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
        # Not-a-number equals nothing, itself included; give it one form that does.
        return "NaN" if number != number else round(number, PLACES) + 0.0
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return str(value)


def rows_key(result: QueryResult) -> Counter:
    """The rows as a collection: each distinct row with how many times it occurs."""
    return Counter(tuple(normalise(v) for v in row) for row in result.rows)


def same_result(a: QueryResult, b: QueryResult) -> bool:
    """Whether two results are the same under the rule above.

    A result cut off at the row limit is never the same as anything: what it
    holds is only part of what the query returns.
    """
    if a.truncated or b.truncated:
        return False
    if len(a.columns) != len(b.columns) or len(a.rows) != len(b.rows):
        return False
    return rows_key(a) == rows_key(b)


# Columns a result may have and still be searched for the reference's columns.
# More than this and trying every arrangement costs too much; the looser rule
# then does not apply.
_LOOSE_MAX_COLUMNS = 7


def same_answer(reference: QueryResult, other: QueryResult) -> str:
    """Whether `other` gives the reference's answer: "exact", "loose" or "" (no).

    Used where a second party answers the same question in its own SQL: a
    solver in validation, a model in evaluation. Its SQL may differ in ways
    that do not change what was found, and the looser rule allows exactly two:

    - its columns may be in another order, and it may return extra columns
      (the customer's id beside the name that was asked for);
    - it may repeat rows the reference returns once, or the other way round
      (one wrote DISTINCT and the other did not).

    Under the looser rule the reference's columns must all be found among the
    other's, and the two must hold the same distinct rows over those columns.
    Nothing else is forgiven: a different value, a missing row or an extra row
    is a different answer.
    """
    if same_result(reference, other):
        return "exact"
    if reference.truncated or other.truncated or not reference.rows or not other.rows:
        return ""
    width = len(reference.columns)
    if width > len(other.columns) or len(other.columns) > _LOOSE_MAX_COLUMNS:
        return ""
    wanted = {tuple(normalise(v) for v in row) for row in reference.rows}
    rows = [tuple(normalise(v) for v in row) for row in other.rows]
    for arrangement in permutations(range(len(other.columns)), width):
        if {tuple(row[i] for i in arrangement) for row in rows} == wanted:
            return "loose"
    return ""


def difference(a: QueryResult, b: QueryResult) -> str:
    """In words, how two results differ, for a check's detail. "" when they are the same."""
    if same_result(a, b):
        return ""
    if a.truncated or b.truncated:
        return "a result was cut off at the row limit"
    if len(a.columns) != len(b.columns):
        return f"{len(a.columns)} columns against {len(b.columns)}"
    if len(a.rows) != len(b.rows):
        return f"{len(a.rows)} rows against {len(b.rows)}"
    only = sum((rows_key(a) - rows_key(b)).values())
    return f"{only} of {len(a.rows)} rows differ"
