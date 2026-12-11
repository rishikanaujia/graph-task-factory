"""The reference SQL is the task its outline describes.

A task's difficulty, the part of the graph it uses and whether it repeats an
earlier task are all read from its outline. They are true of the task only if
the SQL really is that outline: the same tables, and each of the outline's
filters applied to its column with its stored value. An author that swaps a
table or drops a filter has written a different task, whose facets nobody
measured.

A task with no outline (edited by a person, or validated again from its
package) has nothing to follow, and passes.
"""

from __future__ import annotations

from graph_task_factory.engine import sql
from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.errors import SqlError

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

    compared = sql.equalities(sql.Reading(tree, scope.tables))
    absent = [f for f in outline.filters if (f.table, f.column, f.value) not in compared]
    if absent:
        said = "; ".join(f"{f.table}.{f.column} = {f.value!r}" for f in absent)
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The SQL does not apply the outline's filter {said}, with the stored value exactly as given.",
            data={"missing_filters": [f"{f.table}.{f.column}" for f in absent]},
        )
    n = len(outline.filters)
    return CheckResult(
        name=NAME,
        passed=True,
        detail=f"Reads the outline's {len(wanted)} tables and applies its {n} filters.",
        data={"tables": sorted(wanted), "filters": n},
    )
