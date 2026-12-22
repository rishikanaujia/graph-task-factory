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

Of several descriptions, the most varied is taken, then the longer, then the
first by name; of two columns found to describe each other, one pair is kept.
A pair a person rejected is written as rejected, and nothing of it is read or
used. For a pair that stands, the lookup's codes and meanings are read: one
statement, counted against the build's cap, of a table this small.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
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
) -> list[tuple[Ref, Ref]]:
    """Each (code column, description column) the rules link, sorted. Reads nothing from the source."""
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
        described = [d for d in by_table[code[0]] if _describes(d, f, types)]
        if described:
            best = min(described, key=lambda d: (-(d.distinct or 0), -(d.avg_length or 0), d.column))
            found.append((code, (best.table, best.column)))
    return _one_way(found, known)


def _one_way(found: list[tuple[Ref, Ref]], known: Mapping[Ref, ColumnFacts]) -> list[tuple[Ref, Ref]]:
    """Of two columns found to describe each other, the pair whose code is the shorter on average, then the first by
    name: on dw a subject's code and its course number are each unique and as long as the other."""
    pairs = set(found)

    def kept(code: Ref, description: Ref) -> bool:
        if (description, code) not in pairs:
            return True
        return (known[code].avg_length or 0, code[1]) < (known[description].avg_length or 0, description[1])

    return [(c, d) for c, d in found if kept(c, d)]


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


def link(
    connector: Connector,
    schema: SchemaInfo,
    pairs: Iterable[tuple[Ref, Ref]],
    rejected: frozenset[tuple[Ref, Ref]],
    allows: Callable[[], bool],
    max_value_length: int,
) -> DescribedFound:
    """Each pair as it goes into the graph: rejected as a person said, or with its codes and meanings read."""
    result = DescribedFound()
    for code, description in pairs:
        table = code[0]
        if (code, description) in rejected:
            result.pairs.append(Described(table, code[1], description[1], rejected=True))
            continue
        if not allows():
            result.not_read.append(f"{table}.{code[1]}: the build's query cap was reached")
            continue
        try:
            query = sql.outline_query(schema.database_type, table, listed=[code, description], distinct=True)
            read = connector.run(query, LOOKUP_MAX_ROWS + 1)
        except (ConnectorError, SqlError) as e:
            result.not_read.append(f"{table}.{code[1]}: {e}")
            continue
        meanings = sorted(
            {
                (str(c), str(m))
                for c, m in read.rows
                if c is not None and m is not None and str(m).strip() and len(str(m)) <= max_value_length
            }
        )
        if read.truncated or not meanings:
            result.not_read.append(f"{table}.{code[1]}: its codes and meanings could not be read whole")
            continue
        result.pairs.append(Described(table, code[1], description[1], meanings=tuple(meanings)))
    return result
