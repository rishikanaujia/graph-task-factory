"""The reference SQL is the task its outline describes.

A task's difficulty, the part of the graph it uses and whether it repeats an
earlier task are all read from its outline. They are true of the task only if
the SQL really is that outline: the same tables, and each of the outline's
filters applied to its column, of its kind, with its stored values. An author
that swaps a table, drops a filter or writes it as another kind of condition
has written a different task, whose facets nobody measured.

A plain filter or a flag is `column = 'value'` (or the value among an `IN`
list, as before there were kinds); a list of values is an `IN` holding exactly
the outline's values, so that check 6 can take each one out; a value left out
is `column <> 'value'`, `NOT column = 'value'` or `column NOT IN ('value')`.
An outline that keeps only the groups of at least n rows needs
`HAVING COUNT(*) >= n` (docs/product/R17.md).

A task with no outline (edited by a person, or validated again from its
package) has nothing to follow, and passes.
"""

from __future__ import annotations

from graph_task_factory.engine import sql
from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.errors import SqlError
from graph_task_factory.engine.stages.outline import FilterKind, OutlineFilter

NAME = "sql_follows_the_outline"


def check(draft: Draft, context: Context) -> CheckResult:
    outline = context.outline
    if outline is None:
        return CheckResult(name=NAME, passed=True, detail="No outline to follow.")
    scope = context.scope
    try:
        tree = sql.parse(draft.sql, scope.database_type)
    except SqlError as e:
        return CheckResult(name=NAME, passed=False, detail=str(e))

    known = {t.lower(): t for t in scope.tables}
    read = {known.get(t.lower(), t) for t in sql.tables_used(tree)}
    wanted = set(outline.tables)
    if read != wanted:
        extra, missing = sorted(read - wanted), sorted(wanted - read)
        problems = []
        if extra:
            problems.append(f"reads {', '.join(extra)}, which the outline does not")
        if missing:
            problems.append(f"does not read {', '.join(missing)}, which the outline does")
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The SQL {' and '.join(problems)}. Use exactly the outline's tables.",
            data={"extra_tables": extra, "missing_tables": missing},
        )

    reading = sql.Reading(tree, scope.tables)
    equal, found = sql.equalities(reading), sql.conditions(reading)
    absent = [f for f in outline.filters if not _applied(f, equal, found)]
    if absent:
        said = "; ".join(_written(f) for f in absent)
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The SQL does not apply the outline's filter {said}, with the stored values exactly as given.",
            data={"missing_filters": [f"{f.table}.{f.column}" for f in absent]},
        )
    floor = outline.returns.at_least
    if floor is not None and floor not in sql.count_floors(tree):
        return CheckResult(
            name=NAME,
            passed=False,
            detail=(
                f"The SQL does not keep only the groups of at least {floor} rows, as the outline does: "
                f"HAVING COUNT(*) >= {floor}."
            ),
            data={"missing_floor": floor},
        )
    n = len(outline.filters)
    return CheckResult(
        name=NAME,
        passed=True,
        detail=f"Reads the outline's {len(wanted)} tables and applies its {n} filters.",
        data={"tables": sorted(wanted), "filters": n},
    )


def _applied(f: OutlineFilter, equal: set[tuple[str, str, str]], found: set[sql.Condition]) -> bool:
    """Whether the SQL compares the filter's column as the filter says."""
    if f.kind is FilterKind.ONE_OF:
        return sql.Condition(f.table, f.column, "in", frozenset(f.compared)) in found
    if f.kind is FilterKind.NOT:
        left_out = frozenset((f.value,))
        return any(sql.Condition(f.table, f.column, op, left_out) in found for op in ("<>", "not in"))
    return (f.table, f.column, f.value) in equal


def _written(f: OutlineFilter) -> str:
    where = f"{f.table}.{f.column}"
    if f.kind is FilterKind.ONE_OF:
        return f"{where} IN ({', '.join(repr(v) for v in f.compared)}), with exactly these values"
    if f.kind is FilterKind.NOT:
        return f"{where} <> {f.value!r}"
    return f"{where} = {f.value!r}"
