"""Drawing task outlines from the graph, by code.

An outline is what a task will be about before anyone words it: a connected set
of tables, the joins between them, filters on stored values, and what is
returned (docs/DESIGN.md, section 4). No model takes part. That is what makes
generated tasks varied in ways that can be stated and checked:

- an outline can only use joins the graph trusts, so a task cannot ask for a
  join that does not exist;
- its difficulty is read from the graph: how many joins, how many columns hold
  a filtered value, whether the stored spelling is a code;
- two outlines with the same tables, joins, filter columns and shape are
  duplicates, whatever words a model would later put on them.

Joins are walked only from the many side to the unique side. The table an
outline starts from is therefore never multiplied by a join, and a total taken
over it is not inflated.

Shapes drawn so far: filter, join, aggregate, ranking. Lookup and comparison
are in the design and not drawn yet.
"""

from __future__ import annotations

import hashlib
import random
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from graph_task_factory.engine.graph.store import ColumnFacts, GraphStore, usable_join
from graph_task_factory.engine.models import DataType


class Shape(StrEnum):
    FILTER = "filter"  # rows of one table that match a stored value
    JOIN = "join"  # rows listed across joined tables
    AGGREGATE = "aggregate"  # a total or a count, per group
    RANKING = "ranking"  # the top few groups by a total or a count


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OutlineJoin(_Model):
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    # "declared", or "inferred" with the confidence the build gave it.
    origin: str
    confidence: float | None = None


class FilterKind(StrEnum):
    """How a filter compares its column (docs/product/R17.md)."""

    EQUALS = "equals"  # column = 'value'
    ONE_OF = "one_of"  # column IN ('value', 'other', ...)
    NOT = "not"  # column <> 'value', only beside another filter
    FLAG = "flag"  # column = 'value', on a column with exactly two values


class OutlineFilter(_Model):
    table: str
    column: str
    # The value exactly as stored, which is what the SQL must compare with.
    value: str
    # Rows holding the value; for a list of values, rows holding any of them.
    rows: int
    # How many columns of the graph hold this value: 1 means only this one. For a list, the most of any value.
    homes: int
    # "code" when the stored value is not how a person would say it. For a list, when any value is.
    spelling: str
    # Defaults keep a proposal stored before there were kinds readable as it was (GEN-15).
    kind: FilterKind = FilterKind.EQUALS
    # one_of: the list's other values. flag: the column's other value, which the SQL does not compare with.
    others: tuple[str, ...] = ()
    # A code read through its lookup (GRF-9, docs/product/R17.md): "" for none; "code" when the filter compares the
    # code and the question says what it means; "meaning" when the filter compares the lookup's description,
    # reached by a join from the coded column. `means` is then the meaning, or the code it stands for; `through` the
    # description column, or the coded column.
    lookup: str = ""
    means: str = ""
    through: tuple[str, str] | None = None

    @property
    def compared(self) -> tuple[str, ...]:
        """The stored values the SQL compares the column with."""
        return (self.value, *self.others) if self.kind is FilterKind.ONE_OF else (self.value,)

    def describe(self) -> str:
        where = f"{self.table}.{self.column}"
        if self.kind is FilterKind.ONE_OF:
            listed = ", ".join(repr(v) for v in self.compared)
            return f"Filter {where} IN ({listed}) ({self.rows:,} rows), each value as given."
        if self.kind is FilterKind.NOT:
            left_out = f"'{self.value}'"
            return f"Leave out the rows whose {where} is {left_out} ({self.rows:,} rows): {where} <> {left_out}."
        if self.kind is FilterKind.FLAG:
            other = f" and '{self.others[0]}'" if self.others else ""
            return (
                f"Filter {where} = '{self.value}' ({self.rows:,} rows). {where} is a flag, holding only "
                f"'{self.value}'{other}: the question says what being '{self.value}' means, never the stored value."
            )
        if self.lookup == "code" and self.through:
            said = f"{self.through[0]}.{self.through[1]}"
            return (
                f"Filter {where} = '{self.value}' ({self.rows:,} rows). The code '{self.value}' means "
                f"'{self.means}' ({said}): the question says '{self.means}', never the code."
            )
        if self.lookup == "meaning" and self.through:
            coded = f"{self.through[0]}.{self.through[1]}"
            return (
                f"Filter {where} = '{self.value}' ({self.rows:,} rows of {self.through[0]}): the meaning of the code "
                f"'{self.means}' of {coded}, through the lookup table {self.table}."
            )
        return f"Filter {where} = '{self.value}' ({self.rows:,} rows)."


# What a group's rows are summed up by: a count of them, or one of these of a measure. A minimum and a maximum are
# not changed by a row a join repeats, so check 7's rule for totals leaves them out (docs/product/R17.md).
AGGREGATES = ("sum", "avg", "min", "max")


class OutlineMeasure(_Model):
    """A second figure for each group: "count", or one of `AGGREGATES` of `measure`."""

    function: str
    measure: tuple[str, str] | None = None


class OutlineReturn(_Model):
    # Columns listed (filter, join) or grouped by (aggregate, ranking), as (table, column).
    columns: tuple[tuple[str, str], ...]
    # For aggregate and ranking: "count", or one of `AGGREGATES` of `measure`. A ranking orders by it.
    function: str | None = None
    measure: tuple[str, str] | None = None
    # For ranking: how many groups to keep.
    limit: int | None = None
    # For aggregate and ranking, each optional (docs/product/R17.md); an outline stored before reads with neither.
    # A second figure for each group, returned beside the first.
    second: OutlineMeasure | None = None
    # Only the groups of at least this many rows: HAVING COUNT(*) >= at_least.
    at_least: int | None = None


class Facets(_Model):
    """What makes the task hard, read from the graph."""

    joins: int
    # The most columns any filtered value is held by.
    value_ambiguity: int
    # Whether any filter's stored spelling is a code.
    code_spelling: bool
    shape: Shape
    # easy, medium or hard, from the facets above and below.
    difficulty: str
    # How many filters, and how many of them are a list of values or a value left out. Facets stored before
    # these were counted read as one filter or none, of no such kind (docs/product/R17.md).
    filters: int = 0
    lists_or_exclusions: int = 0
    # Whether each group has a second figure, and whether groups are kept by their count (docs/product/R17.md).
    second_measure: bool = False
    keeps_groups: bool = False
    # Whether a filter's code is read through its lookup (GEN-5).
    lookup: bool = False


class Outline(_Model):
    shape: Shape
    # The table the task is about. Joins lead away from it and never multiply its rows.
    root: str
    tables: tuple[str, ...]
    joins: tuple[OutlineJoin, ...]
    filters: tuple[OutlineFilter, ...]
    returns: OutlineReturn
    facets: Facets
    # Same tables, joins, filter columns and shape give the same signature.
    signature: str

    @property
    def each_once(self) -> bool:
        """Whether the outline lists only columns of tables it joins to. Joins lead away from the root, so those
        tables' rows are repeated once for each matching row of the root, and a list of them is asked for with
        each value once (docs/product/R13.md); check 7 refuses one whose result repeats a row."""
        return (
            self.shape in (Shape.FILTER, Shape.JOIN)
            and bool(self.joins)
            and all(table != self.root for table, _ in self.returns.columns)
        )

    def describe(self) -> str:
        """The outline in words, for the model that turns it into an intent and for people."""
        parts = [f"Shape: {self.shape.value}.", f"About the rows of {self.root}."]
        for j in self.joins:
            parts.append(f"Join {j.from_table}.{j.from_column} = {j.to_table}.{j.to_column}.")
        for f in self.filters:
            parts.append(f.describe())
        cols = ", ".join(f"{t}.{c}" for t, c in self.returns.columns)
        r = self.returns
        if self.shape in (Shape.FILTER, Shape.JOIN):
            parts.append(f"Return {cols}.")
            if self.each_once:
                parts.append(f"List each once (SELECT DISTINCT): a join repeats them once for each row of {self.root}.")
        else:
            what = _figure(r.function, r.measure)
            also = f", with {_figure(r.second.function, r.second.measure)}," if r.second else ""
            top = f"the {r.limit} highest groups by " if r.limit else ""
            parts.append(f"Return {top}{what}{also} for each {cols}.")
            if r.at_least is not None:
                parts.append(
                    f"Keep only the groups of at least {r.at_least} rows: HAVING COUNT(*) >= {r.at_least}, "
                    "counted after the filters."
                )
        return " ".join(parts)


def _figure(function: str | None, measure: tuple[str, str] | None) -> str:
    return (
        "a count of rows" if function == "count" or measure is None else f"the {function} of {measure[0]}.{measure[1]}"
    )


@dataclass(frozen=True)
class OutlineOptions:
    """What to draw. Every default is a starting value."""

    count: int = 12
    shapes: tuple[Shape, ...] = (Shape.FILTER, Shape.JOIN, Shape.AGGREGATE, Shape.RANKING)
    # An inferred join is used only at or above this confidence (GEN-2).
    trust_joins_from: float = 0.8
    max_joins: int = 3
    # A join with no unique side multiplies rows. Left out unless asked for.
    allow_many_to_many: bool = False
    # A filter must keep at least this many rows, or the task's result is too thin to mean anything.
    min_filter_rows: int = 5
    # ...and must leave out at least this share of the table, or it does not filter.
    max_filter_share: float = 0.9
    # A column to group by has at most this many values, so a result stays readable.
    max_group_values: int = 50
    ranking_limit: int = 5
    # The most filters an outline holds. A guess, to be set by what is measured on BEAVER's warehouse, whose
    # development questions hold two or three conditions (docs/product/R17.md).
    max_filters: int = 3
    # A list of values holds two or three: enough to be a list, few enough to say in a question.
    max_list_values: int = 3
    # How often an aggregate or ranking outline has a second figure for each group, and keeps groups by their
    # count. Both guesses, to be set by what is measured on BEAVER's warehouse (docs/product/R17.md).
    second_measure_share: float = 0.3
    keep_groups_share: float = 0.25
    # Whether a floor on groups' counts may be drawn beside filters. Only when each outline is tried against the
    # database before it is kept, which sets the floor from the counts after the filters (`stages/trial.py`).
    floors_beside_filters: bool = False
    seed: int = 7
    # Attempts made per outline wanted before giving up on the rest.
    attempts_per_outline: int = 40
    # No join on a column marked as personal data: its name is being kept from the model that writes the SQL.
    hide_personal_names: bool = False


@dataclass
class DrawResult:
    outlines: list[Outline] = field(default_factory=list)
    # Outlines drawn that repeated an earlier one's signature.
    duplicates: int = 0
    # Attempts that could not be completed, by reason.
    dead_ends: dict[str, int] = field(default_factory=dict)
    # Tables that could start an outline, and tables used by the outlines drawn.
    tables_available: int = 0
    tables_used: int = 0


_CODE = re.compile(r"^[A-Z0-9][A-Z0-9_./-]*$")
# Last word of a numeric column's name that says it labels a thing and measures nothing.
_LABEL_NAME = re.compile(r"(^|[^a-z0-9])(code|cd|level|no|num|number|year|type|flag|seq|sequence|order|sort)$", re.I)


def spelling(value: str) -> str:
    """ "code" for a stored value a person would not say as it is: short, no
    spaces, all capitals or digits (`ENT`, `2012SU`, `W`). Otherwise "words"."""
    v = value.strip()
    return "code" if len(v) <= 12 and _CODE.match(v) and not v.isalpha() or (v.isupper() and len(v) <= 4) else "words"


def difficulty(
    joins: int,
    ambiguity: int,
    code: bool,
    filters: int = 1,
    lists_or_exclusions: int = 0,
    second_measure: bool = False,
    keeps_groups: bool = False,
    lookup: bool = False,
) -> str:
    """Easy, medium or hard from what the graph says: one point per join, one
    when a filtered value is in more than three columns, one for a code, one for
    each filter past the first, one for each list of values or value left out,
    one for a second figure per group, one for keeping groups by their count and
    one for a code read through its lookup.
    The points added by docs/product/R17.md are a guess until measured on
    BEAVER's warehouse; an outline with none of them scores as before."""
    points = joins + (1 if ambiguity > 3 else 0) + (1 if code else 0) + max(0, filters - 1) + lists_or_exclusions
    points += int(second_measure) + int(keeps_groups) + int(lookup)
    return "easy" if points <= 1 else "medium" if points == 2 else "hard"


def signature(
    shape: Shape,
    tables: tuple[str, ...],
    joins: tuple[OutlineJoin, ...],
    filters: tuple[OutlineFilter, ...],
    keeps_groups: bool = False,
) -> str:
    """What makes two outlines the same task underneath (GEN-7).

    A list of values or a value left out is named with its column, so that it is not a duplicate of a plain
    filter on that column. A plain filter and a flag are both one value compared with equals, and are named
    by the column alone, as before there were kinds: an earlier proposal or task keeps its signature. Keeping
    groups by their count is named too, and only when it is there, for the same reason.
    """

    def named(f: OutlineFilter) -> str:
        plain = f.kind in (FilterKind.EQUALS, FilterKind.FLAG)
        return f"{f.table}.{f.column}" if plain else f"{f.table}.{f.column}:{f.kind.value}"

    parts = [
        shape.value,
        ",".join(sorted(tables)),
        ";".join(sorted(f"{j.from_table}.{j.from_column}={j.to_table}.{j.to_column}" for j in joins)),
        ";".join(sorted(named(f) for f in filters)),
    ]
    if keeps_groups:
        parts.append("having")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


class _Graph:
    """What drawing needs from a store, read once."""

    def __init__(self, store: GraphStore, options: OutlineOptions) -> None:
        self.store = store
        schema = store.read_schema()
        self.types = {(t.name, c.name): c.data_type for t in schema.tables for c in t.columns}
        self.rows = {t["name"]: t["rows"] or 0 for t in store.snapshot_tables()}
        self.facts: dict[str, list[ColumnFacts]] = defaultdict(list)
        for f in store.column_facts():
            self.facts[f.table].append(f)
        marked = {(f.table, f.column) for fs in self.facts.values() for f in fs if f.personal_data}
        # table -> joins that lead away from it, many side to unique side.
        self.out: dict[str, list[OutlineJoin]] = defaultdict(list)
        for j in store.joins():
            declared = j["origin"] == "declared"
            if not usable_join(j, options.trust_joins_from):
                continue
            ends = {(j["from_table"], j["from_column"]), (j["to_table"], j["to_column"])}
            if options.hide_personal_names and ends & marked:
                continue
            if not declared and j["cardinality"] == "many_to_many" and not options.allow_many_to_many:
                continue
            if j["from_table"] == j["to_table"]:
                continue
            self.out[j["from_table"]].append(
                OutlineJoin(
                    from_table=j["from_table"],
                    from_column=j["from_column"],
                    to_table=j["to_table"],
                    to_column=j["to_column"],
                    origin=j["origin"],
                    confidence=j["confidence"],
                )
            )
        # Coded columns: each column a usable join leads from to a code column the graph links to its description,
        # with that join, the description column and each code's meaning (GRF-9). A rejected pair is not used.
        self.lookups: dict[tuple[str, str], tuple[OutlineJoin, str, dict[str, str]]] = {}
        described = {(d["table"], d["code"]): d for d in store.describes() if d["status"] == "linked"}
        for joins_out in self.out.values():
            for j in joins_out:
                d = described.get((j.to_table, j.to_column))
                if d is not None:
                    self.lookups[(j.from_table, j.from_column)] = (j, d["description"], d["meanings"])
        # Columns the graph found sharing values, directly or through other columns, are one family: every join edge
        # counts, whatever its status or confidence. This is not whether a join may be used (that is `usable_join`)
        # but whether columns hold the same kind of value, so that two filters on them say the same thing twice or
        # contradict each other: a store's region code and a customer's both join to the regions'.
        self.family: dict[tuple[str, str], tuple[str, str]] = {}
        for j in store.joins():
            self._link((j["from_table"], j["from_column"]), (j["to_table"], j["to_column"]))
        self._values: dict[tuple[str, str], list[tuple[str, int]]] = {}

    def _root(self, column: tuple[str, str]) -> tuple[str, str]:
        while self.family.get(column, column) != column:
            column = self.family[column]
        return column

    def _link(self, a: tuple[str, str], b: tuple[str, str]) -> None:
        # The smaller name leads a family, so that the same graph always makes the same families.
        ra, rb = self._root(a), self._root(b)
        if ra != rb:
            self.family[max(ra, rb)] = min(ra, rb)

    def same_family(self, a: tuple[str, str], b: tuple[str, str]) -> bool:
        """Whether two different columns hold the same kind of value, by the joins the graph found."""
        return a != b and self._root(a) == self._root(b)

    def usable(self, f: ColumnFacts) -> bool:
        """A column a task may filter on, list or group by: never one marked as personal data (GEN-11),
        and never one a person excluded."""
        return not f.off_limits

    def filter_columns(self, table: str) -> list[ColumnFacts]:
        return [f for f in self.facts[table] if f.indexed and self.usable(f)]

    def list_columns(self, table: str) -> list[ColumnFacts]:
        return [f for f in self.facts[table] if f.role in ("name", "category") and f.non_null and self.usable(f)]

    def group_columns(self, table: str, limit: int) -> list[ColumnFacts]:
        return [
            f
            for f in self.facts[table]
            if f.role == "category" and f.indexed and 1 < (f.distinct or 0) <= limit and self.usable(f)
        ]

    def measures(self, table: str) -> list[ColumnFacts]:
        return [
            f
            for f in self.facts[table]
            if f.role == "measure"
            and self.types.get((f.table, f.column)) in (DataType.INTEGER, DataType.NUMBER)
            and f.non_null
            and self.usable(f)
            # A number that labels something is not a quantity: nobody wants the
            # average of an access-level code or the sum of a year.
            and not _LABEL_NAME.search(f.column)
        ]

    def values(self, table: str, column: str) -> list[tuple[str, int]]:
        key = (table, column)
        if key not in self._values:
            self._values[key] = self.store.values_of(table, column)
        return self._values[key]


def _walk(graph: _Graph, root: str, steps: int, rng: random.Random) -> tuple[list[str], list[OutlineJoin]]:
    """From `root`, follow up to `steps` joins to tables not yet visited."""
    tables, joins = [root], []
    for _ in range(steps):
        choices = [j for t in tables for j in graph.out[t] if j.to_table not in tables]
        if not choices:
            break
        chosen = rng.choice(sorted(choices, key=lambda j: (j.from_table, j.from_column, j.to_table, j.to_column)))
        joins.append(chosen)
        tables.append(chosen.to_table)
    return tables, joins


# Columns looked at for each filter wanted, before the outline makes do with fewer.
_COLUMNS_PER_FILTER = 8


def _filters(
    graph: _Graph,
    tables: list[str],
    joins: list[OutlineJoin],
    options: OutlineOptions,
    rng: random.Random,
    may_join: bool = True,
) -> list[OutlineFilter]:
    """Up to `options.max_filters` filters on the tables, each on a column of its own: stored values that
    keep some rows and leave some out. The first is never a value left out, which says nothing alone, and no
    filter is drawn that another already decides (`_decided`)."""
    columns = [f for t in tables for f in graph.filter_columns(t)]
    rng.shuffle(columns)
    wanted = rng.randint(1, max(1, options.max_filters))
    chosen: list[OutlineFilter] = []
    for f in columns[: _COLUMNS_PER_FILTER * wanted]:
        if len(chosen) == wanted:
            break
        if any(_decided((f.table, f.column), (c.table, c.column), graph, joins) for c in chosen):
            continue
        # A filter on a lookup's meaning decides which of its rows each row meets: no other filter on that table.
        if any(c.lookup == "meaning" and c.table == f.table for c in chosen):
            continue
        made = _filter_on(graph, f, options, rng, first=not chosen, may_join=may_join)
        if made is None:
            continue
        if made.lookup == "meaning" and made.through is not None:
            if any(
                c.table == made.table or _decided((made.table, made.column), (c.table, c.column), graph, joins)
                for c in chosen
            ):
                continue
            # The lookup table is reached by the join from the coded column, which the outline then follows.
            join = graph.lookups[made.through][0]
            if join not in joins:
                joins.append(join)
            if join.to_table not in tables:
                tables.append(join.to_table)
        chosen.append(made)
    return chosen


def _decided(a: tuple[str, str], b: tuple[str, str], graph: _Graph, joins: list[OutlineJoin]) -> bool:
    """Whether a filter on one column would say again, or contradict, what a filter on the other says
    (docs/product/R17.md).

    Columns the graph links by shared values, directly or through others, hold the same kind of value: a store's
    region code and a customer's, both joined to the regions'. And a filter on a join's column decides which row
    of the joined table each row meets, so any filter on that table is then decided by it: stores in region 'CRK'
    are in one country already, and asking for the United Kingdom as well keeps the same rows or none. On data the
    graph does not hold, two filters can still keep the same rows; check 6 finds that by running the query.
    """
    if graph.same_family(a, b):
        return True
    for j in joins:
        on_join = (j.from_table, j.from_column)
        if (a == on_join and b[0] == j.to_table) or (b == on_join and a[0] == j.to_table):
            return True
    return False


def _filter_on(
    graph: _Graph, f: ColumnFacts, options: OutlineOptions, rng: random.Random, first: bool, may_join: bool = True
) -> OutlineFilter | None:
    """A filter on one column, of a kind its values allow (docs/product/R17.md), or None."""
    total = graph.rows.get(f.table, 0)
    values = graph.values(f.table, f.column)

    def fits(value: str, rows: int) -> bool:
        return (
            rows >= options.min_filter_rows
            and (not total or rows <= options.max_filter_share * total)
            # A value with a space or a line break at either end cannot be said
            # in a question and is easily written wrongly in SQL.
            and value == value.strip()
        )

    def made(kind: FilterKind, picked: list[tuple[str, int]], others: tuple[str, ...] = ()) -> OutlineFilter:
        said = [v for v, _ in picked]
        return OutlineFilter(
            table=f.table,
            column=f.column,
            value=said[0],
            rows=sum(n for _, n in picked),
            homes=max(len(graph.store.find_value(v)) for v in said),
            spelling="code" if any(spelling(v) == "code" for v in said) else "words",
            kind=kind,
            others=tuple(said[1:]) or others,
        )

    if f.distinct == 2 and len(values) == 2:
        # A flag: the rarer side is the one a question asks about ("subjects offered in the fall").
        rarer, other = sorted(values, key=lambda vn: (vn[1], vn[0]))
        return made(FilterKind.FLAG, [rarer], (other[0],)) if fits(*rarer) else None

    fitting = [(v, n) for v, n in values if fits(v, n)]
    if not fitting:
        return None
    kinds = [FilterKind.EQUALS, FilterKind.EQUALS]
    if len(fitting) >= 2 and options.max_list_values >= 2:
        kinds.append(FilterKind.ONE_OF)
    if not first:
        kinds.append(FilterKind.NOT)
    kind = rng.choice(kinds)
    if kind is FilterKind.ONE_OF:
        picked = rng.sample(fitting, k=rng.randint(2, min(options.max_list_values, len(fitting))))
        # The list together must still leave rows out, or it filters nothing.
        if not total or sum(n for _, n in picked) <= options.max_filter_share * total:
            return made(kind, picked)
        kind = FilterKind.EQUALS
    chosen = made(kind, [rng.choice(fitting)])
    return _through_lookup(graph, chosen, rng, may_join) if kind is FilterKind.EQUALS else chosen


def _through_lookup(graph: _Graph, f: OutlineFilter, rng: random.Random, may_join: bool) -> OutlineFilter:
    """A plain filter on a coded column, read through its lookup where the code has a meaning: on the code with
    its meaning said, or on the meaning through the lookup table, one or the other at random (docs/product/R17.md,
    section 3); only on the code where the outline may not join another table. Otherwise the filter as it is."""
    found = graph.lookups.get((f.table, f.column))
    meaning = found[2].get(f.value) if found else None
    if found is None or not meaning:
        return f
    join, description, _ = found
    if not may_join or rng.random() < 0.5:
        return f.model_copy(update={"lookup": "code", "means": meaning, "through": (join.to_table, description)})
    return OutlineFilter(
        table=join.to_table,
        column=description,
        value=meaning,
        rows=f.rows,
        homes=len(graph.store.find_value(meaning)),
        spelling=spelling(meaning),
        lookup="meaning",
        means=f.value,
        through=(f.table, f.column),
    )


# A floor of one row keeps every group, so it says nothing.
_LEAST_FLOOR = 2


def count_floor(values: list[tuple[str, int]]) -> int | None:
    """The median of groups' counts, as the least count a group keeps (docs/product/R17.md): at least half the
    groups reach it. Drawing gives it the graph's count of each value of a column of the root, which are the
    groups' counts only with no filter; trying an outline gives it the counts its query finds, after the filters
    (`stages/trial.py`). The graph holds no totals, so a floor on a total is never drawn. None for fewer than two
    groups, a median below `_LEAST_FLOOR`, or one every group reaches, which check 6 refuses."""
    if len(values) < 2:
        return None
    counts = [n for _, n in values]
    floor = int(statistics.median_low(counts))
    return floor if floor >= _LEAST_FLOOR and floor > min(counts) else None


def _draw_one(graph: _Graph, shape: Shape, root: str, options: OutlineOptions, rng: random.Random) -> Outline | str:
    """One outline of `shape` starting at `root`, or the reason it could not be drawn."""
    # Where the table has joins to follow, follow at least one: a task across
    # tables is what a warehouse makes hard. A filter stays in one table.
    wanted = 0 if shape is Shape.FILTER or options.max_joins < 1 else rng.randint(1, options.max_joins)
    tables, joins = _walk(graph, root, wanted, rng)
    if shape is Shape.JOIN and not joins:
        return "no trusted join leads from the table"

    # Untried, a floor on groups' counts is drawn only with no filter, decided before any is drawn: the graph's
    # count of each value is a group's count only before filters, and with them a floor kept no group in 17 of 21
    # outlines measured on the shipped sample (docs/product/R17.md). Tried, it is drawn beside filters, and the
    # trial sets it from the counts after them.
    floor_wanted = shape in (Shape.AGGREGATE, Shape.RANKING) and rng.random() < options.keep_groups_share
    alone = floor_wanted and not options.floors_beside_filters
    # A filter outline stays in one table, so it reads a code's meaning only on the code.
    may_join = shape is not Shape.FILTER and options.max_joins >= 1
    filters = () if alone else tuple(_filters(graph, tables, joins, options, rng, may_join))
    if shape is Shape.FILTER and not filters:
        return "no value to filter on"

    if shape in (Shape.FILTER, Shape.JOIN):
        # List columns from the far end of the joins where there is one, so the
        # join is needed to answer; never the filtered column itself.
        pool = [f for t in reversed(tables) for f in graph.list_columns(t)]
        pool = [f for f in pool if not any((f.table, f.column) == (x.table, x.column) for x in filters)]
        if shape is Shape.JOIN:
            pool = [f for f in pool if f.table != root] or pool
        if not pool:
            return "no column to list"
        picked = rng.sample(pool, k=min(len(pool), rng.randint(1, 2)))
        returns = OutlineReturn(columns=tuple((f.table, f.column) for f in picked))
    else:
        groups = [f for t in tables for f in graph.group_columns(t, options.max_group_values)]
        groups = [f for f in groups if not any((f.table, f.column) == (x.table, x.column) for x in filters)]
        if not groups:
            return "no column to group by"
        if floor_wanted:
            # The counts the graph holds are the root's own: group on its column where it has one.
            groups = [f for f in groups if f.table == root] or groups
        group = rng.choice(groups)
        # The measure is taken on the root, whose rows no join multiplies.
        measures = graph.measures(root)
        if measures and rng.random() < 0.6:
            measure = rng.choice(measures)
            function, target = rng.choice(AGGREGATES), (measure.table, measure.column)
        else:
            function, target = "count", None
        second = None
        if measures and rng.random() < options.second_measure_share:
            others = [("count", None)] + [(fn, (m.table, m.column)) for m in measures for fn in AGGREGATES]
            others = [o for o in others if o != (function, target)]
            picked_fn, picked_on = rng.choice(others)
            second = OutlineMeasure(function=picked_fn, measure=picked_on)
        at_least = None
        if floor_wanted and group.table == root:
            at_least = count_floor(graph.values(group.table, group.column))
        returns = OutlineReturn(
            columns=((group.table, group.column),),
            function=function,
            measure=target,
            limit=options.ranking_limit if shape is Shape.RANKING else None,
            second=second,
            at_least=at_least,
        )

    # Every joined table must be needed: by a filter, by what is returned, or on the way to one that is.
    needed = {f.table for f in filters} | {t for t, _ in returns.columns} | {root}
    kept: list[OutlineJoin] = []
    for j in reversed(joins):
        if j.to_table in needed:
            kept.append(j)
            needed.add(j.from_table)
    kept.reverse()
    used_tables = tuple(t for t in tables if t in needed)
    if shape is Shape.JOIN and not kept:
        return "the join was not needed by what the outline returns"

    final_joins, final_filters = tuple(kept), tuple(filters)
    ambiguity = max((f.homes for f in final_filters), default=0)
    code = any(f.spelling == "code" for f in final_filters)
    varied = sum(1 for f in final_filters if f.kind in (FilterKind.ONE_OF, FilterKind.NOT))
    second, keeps = returns.second is not None, returns.at_least is not None
    lookup = any(f.lookup for f in final_filters)
    return Outline(
        shape=shape,
        root=root,
        tables=used_tables,
        joins=final_joins,
        filters=final_filters,
        returns=returns,
        facets=Facets(
            joins=len(final_joins),
            value_ambiguity=ambiguity,
            code_spelling=code,
            shape=shape,
            difficulty=difficulty(len(final_joins), ambiguity, code, len(final_filters), varied, second, keeps, lookup),
            filters=len(final_filters),
            lists_or_exclusions=varied,
            second_measure=second,
            keeps_groups=keeps,
            lookup=lookup,
        ),
        signature=signature(shape, used_tables, final_joins, final_filters, keeps),
    )


def draw_outlines(
    store: GraphStore, options: OutlineOptions | None = None, skip: frozenset[str] = frozenset()
) -> DrawResult:
    """Draw up to `options.count` outlines from a graph store.

    The same store, options and seed always give the same outlines. Shapes are
    taken in turn so the mix is even, and the tables used least so far are
    tried first so the outlines spread over the scope (GEN-4). `skip` holds
    signatures already taken, for a run that carries on from an earlier one.
    """
    options = options or OutlineOptions()
    rng = random.Random(options.seed)  # noqa: S311 - reproducible choices, not a secret
    graph = _Graph(store, options)
    roots = sorted(t for t, n in graph.rows.items() if n > 0 and graph.facts.get(t))
    result = DrawResult(tables_available=len(roots))
    if not roots or not options.shapes:
        return result

    seen = set(skip)
    used: dict[str, int] = defaultdict(int)
    attempts = 0
    while len(result.outlines) < options.count and attempts < options.count * options.attempts_per_outline:
        # The shape with the fewest outlines so far, so the mix stays even; the
        # attempt number breaks ties so one shape that cannot be drawn does not
        # block the others.
        drawn_of = {sh: sum(1 for o in result.outlines if o.shape is sh) for sh in options.shapes}
        fewest = min(drawn_of.values())
        behind = [sh for sh in options.shapes if drawn_of[sh] == fewest]
        shape = behind[attempts % len(behind)] if attempts % 4 else options.shapes[attempts % len(options.shapes)]
        attempts += 1
        least = min(used[t] for t in roots)
        candidates = [t for t in roots if used[t] == least]
        if shape is Shape.JOIN:
            # A join outline can only start where a trusted join leads away.
            candidates = [t for t in candidates if graph.out.get(t)] or [t for t in roots if graph.out.get(t)]
            if not candidates:
                result.dead_ends["no trusted join in the graph"] = (
                    result.dead_ends.get("no trusted join in the graph", 0) + 1
                )
                continue
        root = rng.choice(candidates)
        drawn = _draw_one(graph, shape, root, options, rng)
        if isinstance(drawn, str):
            result.dead_ends[drawn] = result.dead_ends.get(drawn, 0) + 1
            # A table that led nowhere is not tried first again.
            used[root] += 1
            continue
        if drawn.signature in seen:
            result.duplicates += 1
            used[root] += 1
            continue
        seen.add(drawn.signature)
        result.outlines.append(drawn)
        for t in drawn.tables:
            used[t] += 1
    result.tables_used = len({t for o in result.outlines for t in o.tables})
    return result
