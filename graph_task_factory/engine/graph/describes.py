"""Codes and what they mean: linking a code column to the column that describes its codes (GRF-9).

A warehouse stores `U` where a person says "Unknown", and building `32` where a
person says "Stata Center". The meaning is in a small table that a larger one
joins to: a lookup. This module finds such pairs by fixed rules on what the
build already knows, never by a model (docs/product/R17.md, section 3):

- the lookup has few rows (`LOOKUP_MAX_ROWS`), was read whole, and its code
  column is unique in it;
- a column of another table joins to the code column by a join that may be
  used to make tasks (`usable_join`);
- the description is a text column of the lookup, a name or a category, no
  shorter on average than the codes, and nearly as varied as they are, so that
  it says what each code means (`MEANINGS_SHARE`);
- neither column is off limits.

Every description that passes is kept, the most varied first, then the
longer, then the first by name; of two columns found to describe each other,
one pair is kept. The lookup's codes and all its descriptions are read in one
statement, counted against the build's cap, of a table this small. When the
first repeats its code (`HOLDS_CODE_SHARE`), the first that does not and is no
longer on average is taken in its place: "Spring Term 2021-2022" says what
2022SP means, "2022SP-Spring Term 2021-2022" says the code again. A longer one
is something else, not the same words without the code: the shipped sample's
products are named "Alpine Walking Boot 1", and the column beside the names
holds JSON. A first description that is only the code gives way to any that
does not repeat it. Otherwise the first is taken. A pair a person
rejected is written as rejected, and nothing of it is read or used; the next
description of that code is considered in its place.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from graph_task_factory.engine import sql
from graph_task_factory.engine.connectors.base import Connector
from graph_task_factory.engine.errors import ConnectorError, SqlError
from graph_task_factory.engine.graph.decisions import Ref
from graph_task_factory.engine.graph.store import ColumnFacts, usable_join
from graph_task_factory.engine.models import DataType, SchemaInfo

# A lookup is small. A guess: dw's lookups hold from 3 to 691 rows, and its smallest table of facts holds more than
# a thousand; a table this small can be read whole in one statement.
LOOKUP_MAX_ROWS = 1_000
# The description must have at least this share as many distinct values as the codes, or many codes share one
# meaning and it says what a group is, not what each code is. A guess, and an addition to the rules as first agreed:
# without it a table of returns (618 rows) had its order numbers "described" by the five reasons for a return.
MEANINGS_SHARE = 0.9
# A description repeats its code when the code stands in it as a word of its own in at least this share of the
# lookup's rows. A guess: of the 39 descriptions on dw's graph of pull request 4, 15 held the code in 75% of rows or
# more ("2022SP-Spring Term 2021-2022"), 2 in half (uses coded as words: "OFFICES" for "OFFICES"), and the rest in
# 28% or fewer, names that happen to hold a code (building 32's name holding "32").
HOLDS_CODE_SHARE = 0.5
_DESCRIBING_ROLES = ("name", "category")


@dataclass(frozen=True)
class Described:
    """A code column, the column that says what its codes mean, and whether a person rejected the pair."""

    table: str
    code: str
    description: str
    rejected: bool = False
    # Each code and its meaning as stored, for a pair that stands.
    meanings: tuple[tuple[str, str], ...] = ()


@dataclass
class DescribedFound:
    pairs: list[Described] = field(default_factory=list)
    # Pairs found whose meanings could not be read, in words.
    not_read: list[str] = field(default_factory=list)


def candidates(
    facts: Iterable[ColumnFacts],
    joins: Iterable[Mapping[str, Any]],
    types: Mapping[Ref, DataType],
    rows: Mapping[str, int | None],
    trust_from: float,
) -> list[tuple[Ref, tuple[Ref, ...]]]:
    """Each code column the rules link, sorted, with every column that may describe it, the most varied first, then
    the longer, then the first by name. Reads nothing from the source."""
    by_table: dict[str, list[ColumnFacts]] = {}
    for f in facts:
        by_table.setdefault(f.table, []).append(f)
    known = {(f.table, f.column): f for fs in by_table.values() for f in fs}
    codes = {
        (j["to_table"], j["to_column"])
        for j in joins
        if usable_join(dict(j), trust_from) and j["from_table"] != j["to_table"]
    }
    found = []
    for code in sorted(codes):
        f = known.get(code)
        if f is None or not _a_code_column(f, rows.get(code[0])):
            continue
        described = sorted(
            (d for d in by_table[code[0]] if _describes(d, f, types)),
            key=lambda d: (-(d.distinct or 0), -(d.avg_length or 0), d.column),
        )
        if described:
            found.append((code, tuple((d.table, d.column) for d in described)))
    return _one_way(found, known)


def _one_way(
    found: list[tuple[Ref, tuple[Ref, ...]]], known: Mapping[Ref, ColumnFacts]
) -> list[tuple[Ref, tuple[Ref, ...]]]:
    """Of two columns found to describe each other, the pair whose code is the shorter on average, then the first by
    name: on dw a subject's code and its course number are each unique and as long as the other."""
    pairs = {(code, d) for code, ds in found for d in ds}

    def kept(code: Ref, description: Ref) -> bool:
        if (description, code) not in pairs:
            return True
        return (known[code].avg_length or 0, code[1]) < (known[description].avg_length or 0, description[1])

    one_way = [(code, tuple(d for d in ds if kept(code, d))) for code, ds in found]
    return [(code, ds) for code, ds in one_way if ds]


def _a_code_column(f: ColumnFacts, table_rows: int | None) -> bool:
    """Unique in a small table read whole."""
    if f.off_limits or f.sampled or not table_rows or table_rows > LOOKUP_MAX_ROWS:
        return False
    return bool(f.non_null) and f.distinct == f.non_null == f.rows_read == table_rows


def _describes(d: ColumnFacts, code: ColumnFacts, types: Mapping[Ref, DataType]) -> bool:
    if d.column == code.column or d.off_limits or d.role not in _DESCRIBING_ROLES:
        return False
    if types.get((d.table, d.column)) is not DataType.TEXT:
        return False
    # A number's length is not measured: any text describes it ("Stata Center" for building 32).
    if code.avg_length is not None and (d.avg_length or 0) < code.avg_length:
        return False
    return (d.distinct or 0) >= MEANINGS_SHARE * (code.distinct or 0)


def holds_code(code: str, meaning: str) -> bool:
    """Whether the code stands in the meaning as a word of its own, case aside: "2022SP" in "2022SP-Spring Term", not
    "32" in "320 Main St". The code is matched as written, never as a pattern; a meaning is no longer than the
    build keeps a value, and a megabyte of hostile text is searched at once (timed in its tests)."""
    code = code.strip()
    if not code:
        return False
    return re.search(rf"(?<!\w){re.escape(code)}(?!\w)", meaning, re.IGNORECASE) is not None


def repeats_code(meanings: Iterable[tuple[str, str]]) -> bool:
    """Whether a description holds its code in at least `HOLDS_CODE_SHARE` of the codes."""
    pairs = list(meanings)
    return bool(pairs) and sum(holds_code(c, m) for c, m in pairs) >= HOLDS_CODE_SHARE * len(pairs)


def only_the_code(meanings: Iterable[tuple[str, str]]) -> bool:
    """Whether a description is its code, case and spaces aside, for at least `HOLDS_CODE_SHARE` of the codes: on dw a
    department's `DLC_CODE` is its key again."""
    pairs = list(meanings)
    same = sum(c.strip().casefold() == m.strip().casefold() for c, m in pairs)
    return bool(pairs) and same >= HOLDS_CODE_SHARE * len(pairs)


def chosen(usable: Sequence[tuple[Ref, tuple[tuple[str, str], ...]]]) -> tuple[Ref, tuple[tuple[str, str], ...]]:
    """Of the descriptions read, in the rules' order, the one that says what the codes mean (see the module's
    docstring)."""
    first = usable[0]
    if not repeats_code(first[1]):
        return first

    def length(m: tuple[tuple[str, str], ...]) -> float:
        return sum(len(meaning) for _, meaning in m) / len(m)

    return next(
        (
            other
            for other in usable[1:]
            if not repeats_code(other[1]) and (only_the_code(first[1]) or length(other[1]) <= length(first[1]))
        ),
        first,
    )


def link(
    connector: Connector,
    schema: SchemaInfo,
    found: Iterable[tuple[Ref, tuple[Ref, ...]]],
    rejected: frozenset[tuple[Ref, Ref]],
    allows: Callable[[], bool],
    max_value_length: int,
) -> DescribedFound:
    """Each code as it goes into the graph: every pair of it a person rejected, as rejected; and of its other
    descriptions, the one `chosen`, with its codes and meanings read. The code and all its descriptions are read in
    one statement."""
    result = DescribedFound()
    for code, descriptions in found:
        table = code[0]
        result.pairs += [Described(table, code[1], d[1], rejected=True) for d in descriptions if (code, d) in rejected]
        standing = [d for d in descriptions if (code, d) not in rejected]
        if not standing:
            continue
        if not allows():
            result.not_read.append(f"{table}.{code[1]}: the build's query cap was reached")
            continue
        try:
            query = sql.outline_query(schema.database_type, table, listed=[code, *standing], distinct=True)
            read = connector.run(query, LOOKUP_MAX_ROWS + 1)
        except (ConnectorError, SqlError) as e:
            result.not_read.append(f"{table}.{code[1]}: {e}")
            continue
        each = [_meanings(read.rows, i, max_value_length) for i in range(1, len(standing) + 1)]
        usable = [(d, m) for d, m in zip(standing, each, strict=True) if m]
        if read.truncated or not usable:
            result.not_read.append(f"{table}.{code[1]}: its codes and meanings could not be read whole")
            continue
        description, meanings = chosen(usable)
        result.pairs.append(Described(table, code[1], description[1], meanings=meanings))
    return result


def _meanings(rows: Iterable[Sequence[Any]], at: int, max_value_length: int) -> tuple[tuple[str, str], ...]:
    """Each code and the description in column `at` of the rows, as stored; a blank or too long meaning is left out."""
    return tuple(
        sorted(
            {
                (str(row[0]), str(row[at]))
                for row in rows
                if row[0] is not None
                and row[at] is not None
                and str(row[at]).strip()
                and len(str(row[at])) <= max_value_length
            }
        )
    )
