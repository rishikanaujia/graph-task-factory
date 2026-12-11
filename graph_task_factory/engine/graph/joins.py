"""Working out which columns join, from names and from the values they share.

Warehouses often declare no keys at all, so the joins a task may use have to be
inferred (docs/DESIGN.md, "Inferring joins"). Three kinds of evidence propose a
pair of columns in different tables:

- `name`: the two columns have the same name;
- `key name`: one is named for the other's table and column, as `orders.customer_id`
  is for `customers.id`;
- `values`: the names differ, but the values indexed for one are nearly all
  among the other's.

Every proposed pair is then measured: how many of each side's distinct values
the other side holds. Where both columns' values are in the graph that is read
from the graph and costs the source nothing; otherwise it is one query to the
source, which compares the values there and returns only counts.

No model is asked, and nothing here decides that a join is right: it scores how
strongly the data supports it, and records the evidence for a person to judge.
Every threshold is a starting value.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from graph_task_factory.engine.graph.store import ColumnFacts
from graph_task_factory.engine.models import SchemaInfo

# Roles whose columns can be one side of a join.
JOINABLE_ROLES = frozenset({"identifier", "category", "name"})
# A column name found in more than this share of the tables says nothing about
# which tables join (a load date, a "created by"). It proposes nothing.
NOISE_SHARE = 0.3
# Below this many tables the share above is meaningless: two of three tables
# sharing a name is a join, not noise.
NOISE_MIN_TABLES = 10
# Distinct values of each side looked at when the source is asked.
OVERLAP_SAMPLE = 1000
# A join scoring below this is not kept at all.
KEEP_FLOOR = 0.3
# For a pair proposed by values alone: the smaller side must be this contained
# in the other, they must share at least this many values, and the smaller side
# must have at least that many, or a pair of flags would qualify.
VALUES_MIN_OVERLAP = 0.9
VALUES_MIN_SHARED = 5
# The most pairs proposed from shared values in one build, the strongest kept. Each is a join to measure
# and keep. A database whose columns all hold the same few values offered millions, held in memory and
# written to the graph. A guess, well above what a warehouse of a few hundred tables gives.
MAX_VALUE_CANDIDATES = 5_000
# Final words of a column name that point at another table's key.
_KEY_WORDS = frozenset({"id", "key", "cd", "code", "no", "num", "number"})

Ref = tuple[str, str]  # (table, column)


@dataclass(frozen=True)
class Candidate:
    a: Ref
    b: Ref
    evidence: str  # "name", "key name", "values", or "person" for a join a person vouched for


@dataclass(frozen=True)
class Measured:
    """One side's distinct values looked at, and how many the other side holds."""

    looked_a: int
    found_a_in_b: int
    looked_b: int
    found_b_in_a: int
    source: str  # "graph" or "source"
    # True when not every distinct value of both sides was looked at.
    partial: bool = False


@dataclass(frozen=True)
class InferredJoin:
    """A join the data supports, with the evidence. `from` is the many side
    where one side is unique, otherwise the side more contained in the other."""

    from_table: str
    from_column: str
    to_table: str
    to_column: str
    evidence: str
    measured: str
    shared: int
    # Share of each side's values looked at that the other side holds. None for a
    # join a person vouched for that could not be measured: nothing is made up.
    overlap_from: float | None
    overlap_to: float | None
    unique_from: bool
    unique_to: bool
    cardinality: str  # many_to_one, one_to_one or many_to_many
    confidence: float | None
    partial: bool = False
    # `inferred`, or `recorded` for a join a person added that nothing here proposed.
    origin: str = "inferred"
    # `proposed`, or what a person decided: `confirmed` or `rejected`.
    status: str = "proposed"


def joinable(fact: ColumnFacts) -> bool:
    return fact.role in JOINABLE_ROLES and bool(fact.non_null)


def _is_unique(fact: ColumnFacts) -> bool:
    """Every value appears once. A sampled profile cannot show that."""
    return bool(fact.non_null) and fact.distinct == fact.non_null and not fact.sampled


def _singular(word: str) -> str:
    w = word.lower()
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _words(name: str) -> list[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return [w for w in re.split(r"[^A-Za-z0-9]+", spaced) if w]


def name_candidates(facts: list[ColumnFacts], table_count: int) -> tuple[list[Candidate], list[str]]:
    """Pairs of joinable columns with the same name in different tables.

    Returns the pairs and the names set aside as noise. Names are compared
    without regard to case.
    """
    by_name: dict[str, list[ColumnFacts]] = defaultdict(list)
    for f in facts:
        if joinable(f):
            by_name[f.column.lower()].append(f)
    pairs, noise = [], []
    for name in sorted(by_name):
        holders = by_name[name]
        tables = {f.table for f in holders}
        if len(tables) < 2:
            continue
        if table_count >= NOISE_MIN_TABLES and len(tables) > NOISE_SHARE * table_count:
            noise.append(holders[0].column)
            continue
        for a, b in combinations(sorted(holders, key=lambda f: (f.table, f.column)), 2):
            if a.table != b.table:
                pairs.append(Candidate((a.table, a.column), (b.table, b.column), "name"))
    return pairs, noise


def key_name_candidates(schema: SchemaInfo, facts: list[ColumnFacts]) -> list[Candidate]:
    """`orders.customer_id` with `customers.id`: a column named for another
    table and one of its columns.

    The column's last word must be a key word (id, key, code, ...) that is the
    whole name of a column in the other table, and the words before it must be
    the other table's name, singular or plural.
    """
    usable = {(f.table, f.column) for f in facts if joinable(f)}
    tables: dict[str, list[tuple[str, dict[str, str]]]] = defaultdict(list)
    for t in schema.tables:
        key = "_".join(_singular(w) for w in _words(t.name))
        tables[key].append((t.name, {c.name.lower(): c.name for c in t.columns}))
    found = []
    for t in schema.tables:
        for c in t.columns:
            words = _words(c.name)
            if len(words) < 2 or words[-1].lower() not in _KEY_WORDS or (t.name, c.name) not in usable:
                continue
            target = "_".join(_singular(w) for w in words[:-1])
            for other, columns in tables.get(target, ()):
                match = columns.get(words[-1].lower())
                if other != t.name and match and (other, match) in usable:
                    found.append(Candidate((t.name, c.name), (other, match), "key name"))
    return found


def value_candidates(
    shared: dict[tuple[Ref, Ref], int], distinct: dict[Ref, int], already: set[frozenset[Ref]]
) -> list[Candidate]:
    """Pairs of differently named indexed columns whose values overlap strongly.

    `shared` and `distinct` come from the graph: values two columns share, and
    how many values each column has there.
    """
    found = []
    for (a, b), n in sorted(shared.items()):
        if frozenset((a, b)) in already or a[1].lower() == b[1].lower():
            continue
        smaller = min(distinct.get(a, 0), distinct.get(b, 0))
        if n >= VALUES_MIN_SHARED and smaller >= VALUES_MIN_SHARED and n / smaller >= VALUES_MIN_OVERLAP:
            found.append((n, Candidate(a, b, "values")))
    # The pairs that share most, and in a fixed order among equals.
    found.sort(key=lambda pair: (-pair[0], pair[1].a, pair[1].b))
    return [candidate for _, candidate in found[:MAX_VALUE_CANDIDATES]]


def confidence(
    evidence: str, measured: Measured, unique_a: bool, unique_b: bool, distinct_a: int, distinct_b: int
) -> float:
    """How strongly the data supports a join, from 0 to 1.

    Starts from the better of the two overlaps: a foreign key's values are all
    among the key's, whatever share of the key's values it uses. Then:

    - neither side unique: both columns repeat their values, as two fact tables
      sharing a term code do. Still a join people write, but weaker evidence;
    - neither side unique and few distinct values: two flag columns holding Y
      and N overlap completely and mean nothing;
    - very few shared values: too little to judge from;
    - proposed by values alone: nothing in the names supports it.
    """
    over_a = measured.found_a_in_b / measured.looked_a if measured.looked_a else 0.0
    over_b = measured.found_b_in_a / measured.looked_b if measured.looked_b else 0.0
    score = max(over_a, over_b)
    if not (unique_a or unique_b):
        score *= 0.85
        if min(distinct_a, distinct_b) <= 10:
            score *= 0.3
    if max(measured.found_a_in_b, measured.found_b_in_a) < 3:
        score *= 0.5
    if evidence == "values":
        score *= 0.9
    return round(min(score, 1.0), 3)


def unmeasured_join(candidate: Candidate, a: ColumnFacts, b: ColumnFacts) -> InferredJoin:
    """A join a person vouched for whose overlap could not be measured. It is kept, with no figures."""
    unique_a, unique_b = _is_unique(a), _is_unique(b)
    # From the many side to the unique side, else by name so the result is stable.
    a_is_from = unique_b if unique_a != unique_b else candidate.a <= candidate.b
    src, dst = (candidate.a, candidate.b) if a_is_from else (candidate.b, candidate.a)
    return InferredJoin(
        from_table=src[0],
        from_column=src[1],
        to_table=dst[0],
        to_column=dst[1],
        evidence=candidate.evidence,
        measured="not measured",
        shared=0,
        overlap_from=None,
        overlap_to=None,
        unique_from=unique_a if a_is_from else unique_b,
        unique_to=unique_b if a_is_from else unique_a,
        cardinality="one_to_one"
        if unique_a and unique_b
        else "many_to_one"
        if unique_a or unique_b
        else "many_to_many",
        confidence=None,
    )


def make_join(
    candidate: Candidate, measured: Measured, a: ColumnFacts, b: ColumnFacts, keep_weak: bool = False
) -> InferredJoin | None:
    """The join a measured candidate amounts to, or None when the data does not support one.

    With `keep_weak`, a join is returned however little the data supports it:
    a person vouched for it, and what was measured is recorded beside it.
    """
    unique_a, unique_b = _is_unique(a), _is_unique(b)
    score = confidence(candidate.evidence, measured, unique_a, unique_b, a.distinct or 0, b.distinct or 0)
    if score < KEEP_FLOOR and not keep_weak:
        return None
    over_a = measured.found_a_in_b / measured.looked_a if measured.looked_a else 0.0
    over_b = measured.found_b_in_a / measured.looked_b if measured.looked_b else 0.0
    # Which side is `from`: the many side when exactly one is unique, else the
    # side more contained in the other, else by name so the result is stable.
    if unique_a != unique_b:
        a_is_from = unique_b
    elif over_a != over_b:
        a_is_from = over_a > over_b
    else:
        a_is_from = candidate.a <= candidate.b
    if unique_a and unique_b:
        cardinality = "one_to_one"
    elif unique_a or unique_b:
        cardinality = "many_to_one"
    else:
        cardinality = "many_to_many"
    src, dst = (candidate.a, candidate.b) if a_is_from else (candidate.b, candidate.a)
    return InferredJoin(
        from_table=src[0],
        from_column=src[1],
        to_table=dst[0],
        to_column=dst[1],
        evidence=candidate.evidence,
        measured=measured.source,
        shared=max(measured.found_a_in_b, measured.found_b_in_a),
        overlap_from=round(over_a if a_is_from else over_b, 3),
        overlap_to=round(over_b if a_is_from else over_a, 3),
        unique_from=unique_a if a_is_from else unique_b,
        unique_to=unique_b if a_is_from else unique_a,
        cardinality=cardinality,
        confidence=score,
        partial=measured.partial,
    )
