"""Reading SQL that a model wrote, so that checks can reason about it.

SQL from a model is data. It is parsed here, never run on trust, and what the
checks need is taken from the parse: whether it is one read-only statement,
which tables and columns it uses, its filters, its joins and its totals.

The parser is sqlglot. The database is still the judge of whether SQL is valid
(the scope check asks it to plan the query); this module only has to
understand the SQL well enough to check it. Where it cannot, it says so, and
the check that asked treats that as a failure.

It also writes one kind of SQL: the query an outline stands for (`outline_query`),
which code runs to try an outline before a model is asked about it
(docs/product/R17.md, section 6). That query is never a task's SQL.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from graph_task_factory.engine.errors import SqlError
from graph_task_factory.engine.models import DatabaseType

DIALECTS = {DatabaseType.MYSQL: "mysql", DatabaseType.POSTGRESQL: "postgres", DatabaseType.SQLITE: "sqlite"}

# Anything that changes data, structure, sessions or locks, wherever it appears.
_WRITES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.TruncateTable,
    exp.Into, exp.Lock, exp.Command, exp.Set, exp.Use, exp.Transaction, exp.Commit, exp.Rollback,
)  # fmt: skip

# Functions whose result changes from one run to the next, or that do something
# other than compute a value. Lower case, as sqlglot names an unknown function.
_UNSTABLE = frozenset(
    {
        "now", "current_timestamp", "current_date", "current_time", "curdate", "curtime", "sysdate",
        "localtime", "localtimestamp", "utc_date", "utc_time", "utc_timestamp", "unix_timestamp",
        "rand", "random", "uuid", "uuid_short", "connection_id", "last_insert_id", "sleep", "benchmark",
        "get_lock", "release_lock", "load_file", "found_rows", "row_count",
    }
)  # fmt: skip
_UNSTABLE_NODES = (
    exp.CurrentDate,
    exp.CurrentTime,
    exp.CurrentTimestamp,
    exp.CurrentDatetime,
    exp.Rand,
    exp.Uuid,
)


# The longest SQL that is read at all. A reference query is a few hundred characters; the edit form
# takes 20,000. Past that, reading it is work a caller can make as long as they like.
MAX_SQL_CHARACTERS = 20_000
# A comment the database does not treat as one: MySQL runs what is inside `/*! ... */`, and MySQL and
# others obey a hint in `/*+ ... */` (one can lift the time limit). To the parser both are comments,
# so what was checked would not be what ran. Refused wherever the characters appear, a text value included.
_LIVE_COMMENTS = ("/*!", "/*+")

# Characters that are not seen, or that make a browser show text in another order than it is in: a
# person reviewing a task would read SQL that is not the SQL that runs. Controls (but for tab and the
# ends of lines), zero-width characters, and the marks that change direction.
_UNSEEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")

# Functions the parser does not know by name and that only compute a value from what they are given.
# With the functions the parser does know, these are the functions a task's SQL may call. Lower case.
_ALLOWED_BY_NAME = frozenset(
    {
        "adddate", "age", "bin", "bin_to_uuid", "bit_and", "bit_or", "cardinality", "conv", "convert_tz", "crc32",
        "daterange", "datetime", "export_set", "field", "from_days", "gcd", "generate_subscripts", "inet6_aton",
        "inet_aton", "is_ipv4", "isfinite", "isnull", "json_agg", "json_array", "json_array_elements",
        "json_array_length", "json_arrayagg", "json_build_object", "json_contains", "json_each", "json_length",
        "json_object_agg", "json_search", "json_typeof", "json_unquote", "json_valid", "json_value", "jsonb_agg",
        "jsonb_array_elements_text", "jsonb_array_length", "jsonb_build_object", "jsonb_each_text",
        "jsonb_extract_path_text", "jsonb_pretty", "jsonb_typeof", "julianday", "lcm", "likelihood", "lower_inc",
        "make_set", "makedate", "maketime", "mid", "num_nulls", "numnode", "oct", "octet_length", "ord",
        "period_diff", "pg_typeof", "printf", "quote", "regexp_matches", "regexp_split_to_array",
        "regexp_split_to_table", "row_to_json", "scale", "sec_to_time", "similarity", "std", "strcmp", "time",
        "time_to_sec", "timediff", "timestampadd", "timezone", "to_json", "to_jsonb", "to_timestamp", "total",
        "trim_scale", "unaccent", "unixepoch", "uuid_to_bin", "weekday", "xmlagg", "yearweek",
        # The clock, where the parser does not know the name. Harmless to call; the check that a result
        # is stable is the one that refuses them in a reference query, and says why.
        "now", "curdate", "curtime", "sysdate", "localtime", "localtimestamp", "utc_date", "utc_time",
        "utc_timestamp", "unix_timestamp", "current_timestamp", "current_date", "current_time",
    }
)  # fmt: skip
# Functions the parser knows that say something of the server or the account, or make rows from nothing
# without end. Not for a task's SQL.
_REFUSED_NODES = (
    exp.CurrentUser,
    exp.SessionUser,
    exp.CurrentRole,
    exp.CurrentVersion,
    exp.CurrentDatabase,
    exp.CurrentSchema,
    exp.ExplodingGenerateSeries,
    exp.GenerateSeries,
)


def parse(sql: str, database_type: DatabaseType) -> exp.Expression:
    """The one statement in `sql`. Raises `SqlError` when it is not exactly one, or cannot be read."""
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise SqlError("No SQL was given")
    if len(text) > MAX_SQL_CHARACTERS:
        raise SqlError(f"The SQL is longer than {MAX_SQL_CHARACTERS:,} characters")
    if _UNSEEN.search(text):
        raise SqlError(
            "The SQL holds a character that is not seen or that changes the order text is shown in, so it "
            "would not read as it runs. Write it without"
        )
    if any(mark in text for mark in _LIVE_COMMENTS):
        raise SqlError(
            "The SQL holds /*! or /*+, which a database runs or obeys though it looks like a comment. Write it without"
        )
    try:
        trees = [t for t in sqlglot.parse(text, read=DIALECTS[database_type]) if t is not None]
    except sqlglot.errors.SqlglotError as e:
        raise SqlError(f"The SQL could not be read: {str(e).splitlines()[0][:200]}") from e
    except RecursionError as e:
        # A few hundred nested brackets are enough. It is refused as SQL that cannot be read, not let
        # through as a fault of whatever asked.
        raise SqlError("The SQL is nested too deeply to be read") from e
    if len(trees) != 1:
        raise SqlError(f"Expected one statement, found {len(trees)}")
    return trees[0]


def not_read_only(tree: exp.Expression) -> str | None:
    """Why the statement is not a plain read, or None when it is one.

    An allow-list, not a list of forbidden words: the statement must be a
    SELECT (or several joined by UNION and the like, or with CTEs), and nothing
    that writes may appear anywhere inside it.
    """
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        return f"it is a {type(tree).__name__.upper()} statement, not a SELECT"
    try:
        for node in tree.walk():
            if isinstance(node, _WRITES):
                return f"it contains {type(node).__name__.upper()}"
            refused = _not_allowed(node)
            if refused:
                return refused
    except RecursionError:
        return "it is nested too deeply to be read"
    return None


def _not_allowed(node: exp.Expression) -> str | None:
    """Why one part of a statement is more than a read of tables, or None.

    **Functions are an allow-list.** A database function can do anything: run
    SQL given to it as text (and so read any table, whatever the scope says),
    read a file on the server, sleep, hold a lock, end another session, call
    another server. So a task's SQL may call the functions the parser knows by
    name, which compute a value from what they are given, less a few that
    speak of the server itself; and a short list of others by name. Anything
    else is refused, a function of the customer's own among them.
    """
    if isinstance(node, exp.Hint):
        return "it gives the database a hint, which can lift the limits its queries run under"
    if isinstance(node, (exp.Parameter, exp.SessionParameter, exp.Placeholder)):
        return f"it reads a variable of the session or the server ({node.sql()[:40]})"
    if isinstance(node, exp.Dot) and isinstance(node.expression, exp.Func):
        return f"it calls a function by a qualified name ({node.sql()[:40]})"
    if isinstance(node, _REFUSED_NODES):
        return f"it calls {node.sql_name().lower()}, which is of the server or the account and not of the data"
    if isinstance(node, (exp.Anonymous, exp.AnonymousAggFunc)) and node.name.lower() not in _ALLOWED_BY_NAME:
        return f"it calls {node.name.lower()}, which is not one of the functions a task's SQL may call"
    return None


def unstable_functions(tree: exp.Expression) -> list[str]:
    """Functions in the statement whose value differs between runs."""
    found = []
    for node in tree.find_all(exp.Func):
        name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
        if name in _UNSTABLE or isinstance(node, _UNSTABLE_NODES):
            found.append(name)
    return sorted(set(found))


def limit_without_order(tree: exp.Expression) -> bool:
    """Whether any SELECT keeps a number of rows without saying which: LIMIT with no ORDER BY."""
    return any(s.args.get("limit") and not s.args.get("order") for s in tree.find_all(exp.Select, exp.SetOperation))


def cte_names(tree: exp.Expression) -> set[str]:
    return {c.alias.lower() for c in tree.find_all(exp.CTE)}


def names_a_cte(table: exp.Table) -> bool:
    """Whether a table in a FROM is a name a WITH gave, where that WITH can be seen from.

    A WITH's names hold only inside the statement it belongs to; a name with a
    schema before it is never one; and inside a WITH, a part sees the parts
    before it and not itself (unless the WITH is recursive). Deciding this for
    the whole statement at once would let `WITH secrets AS (SELECT 1)` in some
    corner make every `secrets` in the statement look like no table at all.
    """
    if table.db or table.catalog:
        return False
    name, came_from, node = table.name.lower(), table, table.parent
    while node is not None:
        with_ = node.args.get("with_") or node.args.get("with")
        if isinstance(with_, exp.With):
            parts = list(with_.expressions)
            if came_from is with_:
                # Reached through one of this WITH's own parts: which one, and so which it can see.
                inside = next((n for n, part in enumerate(parts) if _holds(part, table)), len(parts))
                visible = parts[: inside + 1] if with_.args.get("recursive") else parts[:inside]
            else:
                visible = parts
            if any(part.alias.lower() == name for part in visible):
                return True
        came_from, node = node, node.parent
    return False


def _holds(part: exp.Expression, inner: exp.Expression) -> bool:
    node: exp.Expression | None = inner
    while node is not None:
        if node is part:
            return True
        node = node.parent
    return False


def table_name(table: exp.Table) -> str:
    """A table as the statement names it: with its schema or database when it gives one. A name given
    that way is never one of the scope's, whose tables are known by their own names alone."""
    return ".".join(part for part in (table.catalog, table.db, table.name) if part)


def tables_used(tree: exp.Expression) -> set[str]:
    """Names of the real tables the statement reads; a name a WITH gave is not a table where that WITH
    can be seen. A table named with a schema or a database keeps it, and so is in no scope."""
    return {table_name(t) for t in tree.find_all(exp.Table) if not names_a_cte(t)}


def from_tables(tree: exp.Expression) -> set[str]:
    """The real table each SELECT in the statement selects FROM (not the ones it joins)."""
    found = set()
    for select in tree.find_all(exp.Select):
        source = select.args.get("from_") or select.args.get("from")
        node = source.this if source is not None else None
        if isinstance(node, exp.Table) and not names_a_cte(node):
            found.add(table_name(node))
    return found


@dataclass(frozen=True)
class ColumnUse:
    table: str  # the real table's name, as the schema spells it
    column: str  # the column's name, as the schema spells it
    # True when the column is used only to equate two tables in a join.
    join_only: bool


@dataclass(frozen=True)
class JoinUse:
    """Two columns of two real tables that the statement equates."""

    left: tuple[str, str]
    right: tuple[str, str]


class Reading:
    """A statement read against a schema: which real table each column belongs to.

    `schema` maps each table in scope to its column names. Names are matched
    without regard to case and returned as the schema spells them.
    """

    def __init__(self, tree: exp.Expression, schema: dict[str, set[str]]) -> None:
        self.tree = tree
        self._tables = {t.lower(): t for t in schema}
        self._columns = {t: {c.lower(): c for c in cols} for t, cols in schema.items()}
        # Columns that could not be tied to a table in scope, as written.
        self.unresolved: list[str] = []
        self.columns: list[ColumnUse] = []
        self.joins: list[JoinUse] = []
        self._read()

    def _sources(self, select: exp.Select) -> dict[str, str | None]:
        """alias or name (lower case) -> real table, or None for a CTE or subquery."""
        sources: dict[str, str | None] = {}
        items = [select.args.get("from_") or select.args.get("from")] + list(select.args.get("joins") or [])
        for item in items:
            node = item.this if item is not None else None
            if isinstance(node, exp.Table):
                if names_a_cte(node):
                    real = None
                elif node.db or node.catalog:
                    # Not one of the scope's tables, whatever its last name is.
                    self.unresolved.append(table_name(node))
                    real = None
                else:
                    real = self._tables.get(node.name.lower())
                sources[(node.alias or node.name).lower()] = real
            elif node is not None and node.alias:
                sources[node.alias.lower()] = None
        return sources

    def _resolve(self, column: exp.Column, sources: dict[str, str | None]) -> tuple[str, str] | None | bool:
        """(table, column) for a column of a real table; None for one that comes
        from a CTE or subquery; False when it cannot be tied to anything."""
        name = column.name.lower()
        if column.table:
            key = column.table.lower()
            if key not in sources:
                return False
            real = sources[key]
            if real is None:
                return None
            spelled = self._columns[real].get(name)
            return (real, spelled) if spelled else False
        owners = [t for t in sources.values() if t is not None and name in self._columns[t]]
        if len(owners) == 1:
            return owners[0], self._columns[owners[0]][name]
        if not owners and any(t is None for t in sources.values()):
            return None  # most likely a column of the CTE or subquery
        return False

    def _owned(self, name: str, sources: dict[str, str | None]) -> bool:
        """Whether some real table among the sources has a column of this name."""
        return any(t is not None and name in self._columns[t] for t in sources.values())

    def _read(self) -> None:
        for select in self.tree.find_all(exp.Select):
            own = self._sources(select)
            sources = dict(own)
            # Columns of an outer query may be used inside this one; add them.
            parent = select.parent_select
            while parent is not None:
                for k, v in self._sources(parent).items():
                    sources.setdefault(k, v)
                parent = parent.parent_select
            join_columns: set[int] = set()
            for eq in select.find_all(exp.EQ):
                if eq.find_ancestor(exp.Select) is not select:
                    continue
                left, right = eq.left, eq.right
                # Only where tables are joined or rows kept: an equality in what is returned
                # (CASE WHEN a.secret = b.code ...) says something of the values themselves.
                if not isinstance(eq.find_ancestor(exp.Join, exp.Where, exp.Select), (exp.Join, exp.Where)):
                    continue
                if isinstance(left, exp.Column) and isinstance(right, exp.Column):
                    a, b = self._resolve(left, sources), self._resolve(right, sources)
                    if isinstance(a, tuple) and isinstance(b, tuple) and a[0] != b[0]:
                        self.joins.append(JoinUse(a, b))
                        join_columns.update((id(left), id(right)))
            # Names the SELECT gives its own results (SUM(x) AS total). ORDER BY,
            # GROUP BY and HAVING may use them; they are not columns of a table.
            aliases = {e.alias.lower() for e in select.expressions if e.alias}
            for column in select.find_all(exp.Column):
                if column.find_ancestor(exp.Select) is not select:
                    continue
                if isinstance(column.this, exp.Star):
                    continue  # `t.*`: read with the stars, below
                whole = column.name.lower()
                if not column.table and whole in sources and not self._owned(whole, sources):
                    # A table's own name used as a value (`SELECT c FROM customers c`, `row_to_json(c)`)
                    # is the whole row: every column of it is read.
                    table = sources[whole]
                    if table is not None:
                        self.columns.extend(
                            ColumnUse(table, spelled, False) for spelled in self._columns[table].values()
                        )
                    continue
                resolved = self._resolve(column, sources)
                if resolved is False and not column.table and column.name.lower() in aliases:
                    continue
                if resolved is False:
                    self.unresolved.append(column.sql())
                elif isinstance(resolved, tuple):
                    self.columns.append(ColumnUse(resolved[0], resolved[1], id(column) in join_columns))
            self._read_stars(select, own, sources)

    def _read_stars(self, select: exp.Select, own: dict[str, str | None], sources: dict[str, str | None]) -> None:
        """`*` and `t.*` read every column of the tables they stand for, and are counted as reading each.

        Without this a star names no column, and a statement could return one
        that it may not read (one marked as personal data, or excluded) without
        ever writing its name: `SELECT * FROM customers`, or the same inside a
        subquery or a `WITH` whose columns the outer statement then uses.
        `COUNT(*)` counts rows and reads no column.
        """
        for star in select.find_all(exp.Star):
            if star.find_ancestor(exp.Select) is not select:
                continue
            holder = star.parent
            qualified = isinstance(holder, exp.Column)
            counted = holder.parent if qualified else holder
            if isinstance(counted, exp.Count):
                continue
            if qualified:
                key = holder.table.lower()
                if key not in sources:
                    self.unresolved.append(holder.sql())
                    continue
                tables = [sources[key]]
            else:
                # A bare star is of this SELECT's own FROM, not of a query around it.
                tables = list(own.values())
            for table in tables:
                if table is None:
                    continue  # a subquery or a WITH: its own SELECT is read in its turn
                self.columns.extend(ColumnUse(table, spelled, False) for spelled in self._columns[table].values())


@dataclass(frozen=True)
class Beyond:
    """What a statement reads that it may not: tables outside the scope, columns that cannot be tied to a
    table of the scope, or columns that are off limits (personal data, or excluded by a person)."""

    kind: str  # "tables", "columns" or "off_limits"
    names: tuple[str, ...]

    def says(self) -> str:
        listed = ", ".join(self.names[:6])
        if self.kind == "tables":
            return f"The SQL reads tables that are not in the scope: {listed}."
        if self.kind == "columns":
            return f"These columns are not in the tables the SQL reads: {listed}."
        return f"The SQL uses columns marked as personal data: {listed}. They may only be used to join two tables."


def beyond_the_scope(
    tree: exp.Expression, tables: dict[str, set[str]], off_limits: set[tuple[str, str]]
) -> Beyond | None:
    """What the statement reads beyond what it may, or None when it keeps to the scope.

    The one place this is decided, for reference SQL and for a solver's alike:
    every table is one of the scope's, by its own name; every column can be
    tied to one of them; and no column that is off limits is read, by name, by
    a star, or as part of a whole row, unless it only joins two tables.
    """
    known = {t.lower() for t in tables}
    outside = sorted(t for t in tables_used(tree) if t.lower() not in known)
    if outside:
        return Beyond("tables", tuple(outside))
    reading = Reading(tree, tables)
    if reading.unresolved:
        return Beyond("columns", tuple(sorted(set(reading.unresolved))))
    read = sorted(
        {f"{c.table}.{c.column}" for c in reading.columns if (c.table, c.column) in off_limits and not c.join_only}
    )
    return Beyond("off_limits", tuple(read)) if read else None


def equalities(reading: Reading) -> set[tuple[str, str, str]]:
    """Every (table, column, text) the statement compares a column with: `column = 'text'`
    and `column IN ('a', 'b')`. Used to see that a filter the task is about is really there."""
    found: set[tuple[str, str, str]] = set()
    for select in reading.tree.find_all(exp.Select):
        sources = reading._sources(select)
        for node in select.find_all(exp.EQ, exp.In):
            if node.find_ancestor(exp.Select) is not select:
                continue
            if isinstance(node, exp.In):
                column, literals = node.this, [v for v in node.expressions if isinstance(v, exp.Literal)]
            else:
                sides = (node.left, node.right)
                column = next((x for x in sides if isinstance(x, exp.Column)), None)
                literals = [x for x in sides if isinstance(x, exp.Literal)]
            if not isinstance(column, exp.Column):
                continue
            resolved = reading._resolve(column, sources)
            if isinstance(resolved, tuple):
                found.update((resolved[0], resolved[1], str(v.this)) for v in literals)
    return found


@dataclass(frozen=True)
class Condition:
    """A column compared with stored values: `=` one value, `<>` one value, `in` or `not in` a list of them."""

    table: str
    column: str
    op: str
    values: frozenset[str]


def conditions(reading: Reading) -> set[Condition]:
    """Every comparison of a column with literal values in the statement, with its kind. `NOT column = 'v'` is
    read as `<>`. Used to see that each of an outline's conditions is really there, of its kind
    (docs/product/R17.md)."""
    found: set[Condition] = set()
    for select in reading.tree.find_all(exp.Select):
        sources = reading._sources(select)
        for node in select.find_all(exp.EQ, exp.NEQ, exp.In):
            if node.find_ancestor(exp.Select) is not select:
                continue
            around = node.parent
            while isinstance(around, exp.Paren):
                around = around.parent
            negated = isinstance(around, exp.Not)
            if isinstance(node, exp.In):
                if node.args.get("query") is not None:
                    continue
                column, literals = node.this, [v for v in node.expressions if isinstance(v, exp.Literal)]
                if len(literals) != len(node.expressions):
                    continue
                op = "not in" if negated else "in"
            else:
                sides = (node.left, node.right)
                column = next((x for x in sides if isinstance(x, exp.Column)), None)
                literals = [x for x in sides if isinstance(x, exp.Literal)]
                if len(literals) != 1:
                    continue
                op = "<>" if isinstance(node, exp.NEQ) != negated else "="
            if not isinstance(column, exp.Column):
                continue
            resolved = reading._resolve(column, sources)
            if isinstance(resolved, tuple):
                found.add(Condition(resolved[0], resolved[1], op, frozenset(str(v.this) for v in literals)))
    return found


def count_floors(tree: exp.Expression) -> set[int]:
    """Every least count a HAVING keeps groups by: `COUNT(*) >= n`, written either way round, or `COUNT(*) > m`,
    which keeps the same groups as `>= m + 1`, since a count is a whole number. Used to see that an outline's
    floor on its groups is really there (docs/product/R17.md)."""
    found: set[int] = set()
    for having in tree.find_all(exp.Having):
        for node in having.find_all(exp.GTE, exp.GT, exp.LTE, exp.LT):
            left, right = node.left, node.right
            # `n <= COUNT(*)` is `COUNT(*) >= n`.
            flipped = isinstance(node, exp.LTE | exp.LT)
            counted, bound = (right, left) if flipped else (left, right)
            if not (isinstance(counted, exp.Count) and isinstance(counted.this, exp.Star)):
                continue
            if not (isinstance(bound, exp.Literal) and bound.is_int):
                continue
            n = int(bound.this)
            found.add(n + 1 if isinstance(node, exp.GT | exp.LT) else n)
    return found


@dataclass(frozen=True)
class Clause:
    """One condition of a WHERE or HAVING that could be taken out, or one value of a list in one."""

    text: str  # the condition as written; for a value of a list, the value
    without: str  # the whole statement with it removed
    of: str = ""  # for a value of a list, the condition it is a value of

    def said(self) -> str:
        """What is taken out, in words."""
        return f"the value {self.text} of {self.of}" if self.of else f"the condition {self.text}"


def removable_clauses(tree: exp.Expression, database_type: DatabaseType) -> list[Clause]:
    """Every condition joined by AND in a WHERE or HAVING, each with the statement that results from removing it,
    and every value of a list of two or more literal values in one of them (`IN`, `NOT IN`), each with the
    statement that results from removing that value alone (VAL-6).

    A condition that equates columns of two tables is a join written in the
    WHERE and is not offered: removing it turns the join into a product.
    """
    dialect = DIALECTS[database_type]
    found = []
    for index, select in enumerate(tree.find_all(exp.Select)):
        for kind in ("where", "having"):
            holder = select.args.get(kind)
            if holder is None:
                continue
            conditions = list(holder.this.flatten()) if isinstance(holder.this, exp.And) else [holder.this]
            for position, condition in enumerate(conditions):
                if isinstance(condition, exp.EQ) and all(
                    isinstance(s, exp.Column) for s in (condition.left, condition.right)
                ):
                    continue
                copy = tree.copy()
                target = list(copy.find_all(exp.Select))[index]
                target_holder = target.args[kind]
                rest = [c for i, c in enumerate(_conditions(target_holder)) if i != position]
                if rest:
                    combined = rest[0]
                    for extra in rest[1:]:
                        combined = exp.And(this=combined, expression=extra)
                    target_holder.set("this", combined)
                else:
                    target.set(kind, None)
                said = condition.sql(dialect=dialect)
                found.append(Clause(text=said, without=copy.sql(dialect=dialect)))
                found.extend(_list_values(tree, index, kind, position, said, dialect))
    return found


def _list_values(tree: exp.Expression, index: int, kind: str, position: int, said: str, dialect: str) -> list[Clause]:
    """For a condition that is a list of literal values, one clause per value: the statement with that value
    alone taken out of the list. A value whose removal changes nothing is decoration, as a condition is."""
    condition = _conditions(list(tree.find_all(exp.Select))[index].args[kind])[position]
    listed = condition.this if isinstance(condition, exp.Not) else condition
    if not isinstance(listed, exp.In) or listed.args.get("query") is not None:
        return []
    values = listed.expressions
    if len(values) < 2 or not all(isinstance(v, exp.Literal) for v in values):
        return []
    clauses = []
    for at, value in enumerate(values):
        copy = tree.copy()
        target = _conditions(list(copy.find_all(exp.Select))[index].args[kind])[position]
        target_list = target.this if isinstance(target, exp.Not) else target
        target_list.set("expressions", [v for i, v in enumerate(target_list.expressions) if i != at])
        clauses.append(Clause(text=value.sql(dialect=dialect), without=copy.sql(dialect=dialect), of=said))
    return clauses


def _conditions(holder: exp.Expression) -> list[exp.Expression]:
    return list(holder.this.flatten()) if isinstance(holder.this, exp.And) else [holder.this]


@dataclass(frozen=True)
class Total:
    """A SUM, AVG or COUNT in the statement, with the real tables its argument reads."""

    text: str
    tables: frozenset[str]
    distinct: bool


def totals(reading: Reading, database_type: DatabaseType) -> list[Total]:
    """Totals a repeated row would change: SUM, AVG and COUNT. MIN and MAX are not, and are left out."""
    dialect = DIALECTS[database_type]
    by_id = {}
    for select in reading.tree.find_all(exp.Select):
        sources = reading._sources(select)
        for agg in select.find_all(exp.Sum, exp.Avg, exp.Count):
            if agg.find_ancestor(exp.Select) is not select:
                continue
            tables = set()
            for column in agg.find_all(exp.Column):
                resolved = reading._resolve(column, sources)
                if isinstance(resolved, tuple):
                    tables.add(resolved[0])
            distinct = bool(agg.find(exp.Distinct))
            by_id[id(agg)] = Total(agg.sql(dialect=dialect), frozenset(tables), distinct)
    return list(by_id.values())


def listed_tables(reading: Reading) -> frozenset[str] | None:
    """The real tables a list returns columns of, or None when the statement is not a plain list.

    A plain list is one SELECT (no UNION and the like) with no DISTINCT, no GROUP BY and no aggregate in what it
    returns: each row it reads is a row of the result, so a row that a join repeats is a repeated row. None too
    when a returned column cannot be tied to a real table (it comes from a CTE or a subquery): then which table
    the rows are of is not known here, and nothing is said.
    """
    select = reading.tree
    if not isinstance(select, exp.Select):
        return None
    if select.args.get("distinct") or select.args.get("group"):
        return None
    if any(e.find(exp.AggFunc) for e in select.expressions):
        return None
    sources = reading._sources(select)
    tables: set[str] = set()
    for expression in select.expressions:
        if isinstance(expression, exp.Star) or (
            isinstance(expression, exp.Column) and isinstance(expression.this, exp.Star)
        ):
            star = expression if isinstance(expression, exp.Star) else expression.this
            holder = star.parent if isinstance(star.parent, exp.Column) else None
            qualified = holder is not None and holder.table
            named = [sources.get(holder.table.lower())] if qualified else list(sources.values())
            if any(t is None for t in named):
                return None
            tables.update(t for t in named if t is not None)
            continue
        for column in expression.find_all(exp.Column):
            if column.find_ancestor(exp.Select) is not select:
                return None  # a subquery among what is returned
            resolved = reading._resolve(column, sources)
            if not isinstance(resolved, tuple):
                return None
            tables.add(resolved[0])
    return frozenset(tables) if tables else None


# The functions an outline's figure may be, as sqlglot builds them.
_FIGURES: dict[str, type[exp.Func]] = {"sum": exp.Sum, "avg": exp.Avg, "min": exp.Min, "max": exp.Max}


def _named(table: str, column: str) -> exp.Column:
    return exp.column(column, table=table, quoted=True)


def _table(name: str) -> exp.Table:
    return exp.Table(this=exp.to_identifier(name, quoted=True))


def _ordered(node: exp.Expression, desc: bool, dialect: str) -> exp.Ordered:
    """Ordered as the database orders it by itself: without saying where nulls go, sqlglot writes it out for
    each database, in MySQL as a CASE."""
    ordering = sqlglot.Dialect.get_or_raise(dialect).NULL_ORDERING
    nulls_first = ordering == ("nulls_are_large" if desc else "nulls_are_small")
    return exp.Ordered(this=node, desc=desc, nulls_first=nulls_first)


def _figure(function: str, measure: tuple[str, str] | None) -> exp.Expression:
    if function == "count" or measure is None:
        return exp.Count(this=exp.Star())
    if function not in _FIGURES:
        raise SqlError(f"No figure is written as {function!r}.")
    return _FIGURES[function](this=_named(*measure))


def _compared(c: Condition) -> exp.Expression:
    column = _named(c.table, c.column)
    # Sorted, so that the same outline always writes the same query.
    values = [exp.Literal.string(v) for v in sorted(c.values)]
    if c.op in ("in", "not in"):
        listed = exp.In(this=column, expressions=values)
        return exp.Not(this=listed) if c.op == "not in" else listed
    if len(values) != 1:
        raise SqlError(f"A condition {c.op!r} compares one value, not {len(values)}.")
    if c.op == "=":
        return exp.EQ(this=column, expression=values[0])
    if c.op == "<>":
        return exp.NEQ(this=column, expression=values[0])
    raise SqlError(f"No condition is written as {c.op!r}.")


def outline_query(
    database_type: DatabaseType,
    root: str,
    joins: Sequence[tuple[str, str, str, str]] = (),
    conditions: Sequence[Condition] = (),
    listed: Sequence[tuple[str, str]] = (),
    distinct: bool = False,
    grouped: tuple[str, str] | None = None,
    figures: Sequence[tuple[str, tuple[str, str] | None]] = (),
    at_least: int | None = None,
    top: int | None = None,
) -> str:
    """The query an outline stands for, from plain names and values, every name quoted for the dialect.

    Joins are (from table, from column, to table, to column), each an inner join from a table already read.
    With `grouped`, the query returns that column and each figure for each of its groups, keeps only the groups
    of at least `at_least` rows, and with `top` the highest groups by the first figure; otherwise it lists
    `listed`. Code builds it from what the graph holds, so nothing in it is a model's (docs/product/R17.md)."""
    if grouped is not None:
        group = _named(*grouped)
        said = [exp.alias_(_figure(fn, on), f"figure_{n}", quoted=True) for n, (fn, on) in enumerate(figures, 1)]
        query = exp.select(group, *said)
    else:
        query = exp.select(*(_named(*c) for c in listed))
        if distinct:
            query = query.distinct()
    dialect = DIALECTS[database_type]
    query = query.from_(_table(root))
    for from_table, from_column, to_table, to_column in joins:
        on = exp.EQ(this=_named(from_table, from_column), expression=_named(to_table, to_column))
        query = query.join(_table(to_table), on=on)
    if conditions:
        query = query.where(exp.and_(*(_compared(c) for c in conditions)))
    if grouped is not None:
        query = query.group_by(_named(*grouped))
        if at_least is not None:
            query = query.having(exp.GTE(this=exp.Count(this=exp.Star()), expression=exp.Literal.number(at_least)))
        if top is not None and figures:
            # The second key fixes the order of groups with the same figure, so the same groups are kept every time.
            first = _ordered(_figure(*figures[0]), True, dialect)
            query = query.order_by(first, _ordered(_named(*grouped), False, dialect)).limit(top)
    return query.sql(dialect=dialect)
