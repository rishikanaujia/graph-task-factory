"""The names of the hard checks, in the order they run, where the API can read them.

The checks themselves are the engine's (`engine/checks`), which the API may not
import. A page that says what an edit will be put through names them from
here; a test holds this list to the engine's own.
"""

from __future__ import annotations

HARD_CHECK_NAMES = (
    "sql_is_one_read_only_query",
    "question_has_no_solution",
    "sql_uses_only_the_scope",
    "sql_follows_the_outline",
    "joins_are_sound",
    "result_is_meaningful",
    "result_is_stable",
    "every_clause_matters",
    "solvers_agree",
)
