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


class OutlineFilter(_Model):
    table: str
    column: str
    # The value exactly as stored, which is what the SQL must compare with.
    value: str
    rows: int
    # How many columns of the graph hold this value: 1 means only this one.
    homes: int
    # "code" when the stored value is not how a person would say it.
    spelling: str


class OutlineReturn(_Model):
    # Columns listed (filter, join) or grouped by (aggregate, ranking), as (table, column).
    columns: tuple[tuple[str, str], ...]
    # For aggregate and ranking: "count", or "sum" / "avg" of `measure`.
    function: str | None = None
    measure: tuple[str, str] | None = None
    # For ranking: how many groups to keep.
    limit: int | None = None


class Facets(_Model):
    """What makes the task hard, read from the graph."""

    joins: int
    # The most columns any filtered value is held by.
    value_ambiguity: int
    # Whether any filter's stored spelling is a code.
    code_spelling: bool
    shape: Shape
    # easy, medium or hard, from the three above.
    difficulty: str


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
            parts.append(f"Filter {f.table}.{f.column} = '{f.value}' ({f.rows:,} rows).")
        cols = ", ".join(f"{t}.{c}" for t, c in self.returns.columns)
        r = self.returns
        if self.shape in (Shape.FILTER, Shape.JOIN):
            parts.append(f"Return {cols}.")
            if self.each_once:
                parts.append(f"List each once (SELECT DISTINCT): a join repeats them once for each row of {self.root}.")
        else:
            what = "a count of rows" if r.function == "count" else f"the {r.function} of {r.measure[0]}.{r.measure[1]}"
            top = f"the {r.limit} highest groups by " if r.limit else ""
            parts.append(f"Return {top}{what} for each {cols}.")
        return " ".join(parts)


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


def difficulty(joins: int, ambiguity: int, code: bool) -> str:
    """Easy, medium or hard from what the graph says: one point per join, one
    when a filtered value is in more than three columns, one for a code."""
    points = joins + (1 if ambiguity > 3 else 0) + (1 if code else 0)
    return "easy" if points <= 1 else "medium" if points == 2 else "hard"


def signature(
    shape: Shape, tables: tuple[str, ...], joins: tuple[OutlineJoin, ...], filters: tuple[OutlineFilter, ...]
) -> str:
    """What makes two outlines the same task underneath (GEN-7)."""
    parts = [
        shape.value,
        ",".join(sorted(tables)),
        ";".join(sorted(f"{j.from_table}.{j.from_column}={j.to_table}.{j.to_column}" for j in joins)),
        ";".join(sorted(f"{f.table}.{f.column}" for f in filters)),
    ]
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
        self._values: dict[tuple[str, str], list[tuple[str, int]]] = {}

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


def _filter(graph: _Graph, tables: list[str], options: OutlineOptions, rng: random.Random) -> OutlineFilter | None:
    """A filter on one of the tables: a stored value that keeps some rows and leaves some out."""
    columns = [f for t in tables for f in graph.filter_columns(t)]
    rng.shuffle(columns)
    for f in columns[:8]:
        total = graph.rows.get(f.table, 0)
        fitting = [
            (v, n)
            for v, n in graph.values(f.table, f.column)
            if n >= options.min_filter_rows
            and (not total or n <= options.max_filter_share * total)
            # A value with a space or a line break at either end cannot be said
            # in a question and is easily written wrongly in SQL.
            and v == v.strip()
        ]
        if not fitting:
            continue
        value, rows = rng.choice(fitting)
        homes = len(graph.store.find_value(value))
        return OutlineFilter(
            table=f.table, column=f.column, value=value, rows=rows, homes=homes, spelling=spelling(value)
        )
    return None


def _draw_one(graph: _Graph, shape: Shape, root: str, options: OutlineOptions, rng: random.Random) -> Outline | str:
    """One outline of `shape` starting at `root`, or the reason it could not be drawn."""
    # Where the table has joins to follow, follow at least one: a task across
    # tables is what a warehouse makes hard. A filter stays in one table.
    wanted = 0 if shape is Shape.FILTER or options.max_joins < 1 else rng.randint(1, options.max_joins)
    tables, joins = _walk(graph, root, wanted, rng)
    if shape is Shape.JOIN and not joins:
        return "no trusted join leads from the table"

    chosen_filter = _filter(graph, tables, options, rng)
    filters = (chosen_filter,) if chosen_filter else ()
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
        group = rng.choice(groups)
        # The measure is taken on the root, whose rows no join multiplies.
        measures = graph.measures(root)
        if measures and rng.random() < 0.6:
            measure = rng.choice(measures)
            function, target = rng.choice(["sum", "avg"]), (measure.table, measure.column)
        else:
            function, target = "count", None
        returns = OutlineReturn(
            columns=((group.table, group.column),),
            function=function,
            measure=target,
            limit=options.ranking_limit if shape is Shape.RANKING else None,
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
            difficulty=difficulty(len(final_joins), ambiguity, code),
        ),
        signature=signature(shape, used_tables, final_joins, final_filters),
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
