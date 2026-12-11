"""Stage 5, validate: run the hard checks on a draft, in order.

The checks are `checks.HARD_CHECKS`. They run in that order and stop at the
first that fails, because each later check relies on the earlier ones: there is
no result to compare if the query did not run. No setting skips or reorders
them, and a task is accepted only when every one has run and passed.
"""

from __future__ import annotations

from graph_task_factory.engine.checks import HARD_CHECKS, CheckResult, Context, Draft, Scope, TrustedJoin
from graph_task_factory.engine.graph.store import GraphStore, usable_join
from graph_task_factory.engine.models import DatabaseType


def scope_from_store(store: GraphStore, trust_joins_from: float = 0.8) -> Scope:
    """What tasks may use, read from the graph: tables and columns, columns
    marked as personal data, and the joins the graph trusts."""
    schema = store.read_schema()
    joins = []
    for j in store.joins():
        declared = j["origin"] == "declared"
        if not usable_join(j, trust_joins_from):
            continue
        joins.append(
            TrustedJoin(
                many=(j["from_table"], j["from_column"]),
                one=(j["to_table"], j["to_column"]),
                # A declared foreign key points at a key, which is unique.
                has_unique_side=declared or j["cardinality"] != "many_to_many",
            )
        )
    return Scope(
        database_type=DatabaseType(store.source()["database_type"]),
        tables={t.name: {c.name for c in t.columns} for t in schema.tables},
        # Columns no task may read out: personal data, and those a person excluded.
        personal={(f.table, f.column) for f in store.column_facts() if f.off_limits},
        joins=joins,
    )


def validate(draft: Draft, context: Context) -> list[CheckResult]:
    """The result of each check that ran. The last one is the first failure, if any failed."""
    context.result = None
    results = []
    for _name, check in HARD_CHECKS:
        result = check(draft, context)
        results.append(result)
        if not result.passed:
            break
    return results


def passed(results: list[CheckResult]) -> bool:
    """Every hard check ran and passed."""
    return len(results) == len(HARD_CHECKS) and all(r.passed for r in results)
