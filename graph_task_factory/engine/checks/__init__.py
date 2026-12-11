"""The checks a task must pass. One module per check, each returning a `CheckResult`.

`HARD_CHECKS` is the list, in the order they run. It is a tuple in the code and
no setting changes it: a check cannot be switched off (VAL-10).
"""

from __future__ import annotations

from collections.abc import Callable

from graph_task_factory.engine.checks import (
    every_clause_matters,
    joins_are_sound,
    question_has_no_solution,
    result_is_meaningful,
    result_is_stable,
    solvers_agree,
    sql_follows_the_outline,
    sql_is_one_read_only_query,
    sql_uses_only_the_scope,
)
from graph_task_factory.engine.checks.base import CheckResult, Context, Draft, Limits, Scope, TrustedJoin

Check = Callable[[Draft, Context], CheckResult]

# In order: each later check relies on the ones before it having passed. The
# question is checked before anything is run, because it costs nothing.
HARD_CHECKS: tuple[tuple[str, Check], ...] = (
    (sql_is_one_read_only_query.NAME, sql_is_one_read_only_query.check),
    (question_has_no_solution.NAME, question_has_no_solution.check),
    (sql_uses_only_the_scope.NAME, sql_uses_only_the_scope.check),
    (sql_follows_the_outline.NAME, sql_follows_the_outline.check),
    (joins_are_sound.NAME, joins_are_sound.check),
    (result_is_meaningful.NAME, result_is_meaningful.check),
    (result_is_stable.NAME, result_is_stable.check),
    (every_clause_matters.NAME, every_clause_matters.check),
    # Last, because it is the only one that calls a model: nothing is asked of
    # a solver about SQL the cheaper checks already refused.
    (solvers_agree.NAME, solvers_agree.check),
)

__all__ = ["HARD_CHECKS", "Check", "CheckResult", "Context", "Draft", "Limits", "Scope", "TrustedJoin"]
