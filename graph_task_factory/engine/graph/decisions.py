"""What a person decided about a graph, for the build to apply.

A build infers: which columns are personal data, which columns join. A person
knows better about their own database, and what they decide outranks what was
inferred and survives every rebuild (GRF-12, GRF-19). The engine does not store
decisions; it is handed them with each build and writes their effect into the
new store.

Where two decisions about one thing disagree, the cautious one holds: a join
both confirmed and rejected is rejected, a column both included and marked is
marked, and an excluded column is excluded whatever else is said of it.
"""

from __future__ import annotations

from dataclasses import dataclass

# A column: its table and its name.
Ref = tuple[str, str]
# A join without a direction: the two columns it is between.
Pair = frozenset[Ref]


def pair(a: Ref, b: Ref) -> Pair:
    return frozenset((a, b))


@dataclass(frozen=True)
class Note:
    """What a person wrote about a table, or about one of its columns."""

    table: str
    text: str
    # Empty for a note on the table itself.
    column: str = ""
    author: str = ""


@dataclass(frozen=True)
class Decisions:
    # Joins to use whatever their confidence, and joins never to use.
    confirmed_joins: frozenset[Pair] = frozenset()
    rejected_joins: frozenset[Pair] = frozenset()
    # Joins inference did not propose, which a person says exist. Measured like any other and then used.
    added_joins: frozenset[Pair] = frozenset()
    # Columns whose values are not to be read or indexed, and that no task is to filter on or return.
    excluded_columns: frozenset[Ref] = frozenset()
    # Columns the rules mark as personal data and a person says are not.
    included_columns: frozenset[Ref] = frozenset()
    # Columns the rules did not mark and a person says are personal data.
    marked_columns: frozenset[Ref] = frozenset()
    notes: tuple[Note, ...] = ()
    # Codes a person says the column found for them does not describe: (code column, description column), both of
    # one table. Kept as rejected, and never used (GRF-9).
    rejected_descriptions: frozenset[tuple[Ref, Ref]] = frozenset()

    @property
    def joins_to_use(self) -> frozenset[Pair]:
        """Every join a person vouches for, less any they also rejected."""
        return (self.confirmed_joins | self.added_joins) - self.rejected_joins
