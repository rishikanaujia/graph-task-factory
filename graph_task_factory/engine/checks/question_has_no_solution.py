"""Check 5: the question does not contain the solution.

Proves the task is not given away. The question must not hold:

- SQL: a SELECT ... FROM, a JOIN ... ON, a GROUP BY or the like;
- an identifier of the scope that no person would say: a table or column name
  with an underscore or a digit in it (`region_cd`, `FCLT_ROOMS`).

A table or column whose name is an ordinary word (`customers`, `status`) is not
a giveaway: a person asking about customers says "customers".
"""

from __future__ import annotations

import re

from graph_task_factory.engine.checks.base import CheckResult, Context, Draft

NAME = "question_has_no_solution"

_SQL = (
    re.compile(r"\bselect\b.+\bfrom\b", re.I | re.S),
    re.compile(r"\bjoin\b.+\bon\b.+=", re.I | re.S),
    re.compile(r"\bgroup\s+by\b", re.I),
    re.compile(r"\border\s+by\b", re.I),
    re.compile(r"\bwhere\b.+(=|<>|\blike\b)", re.I | re.S),
)
# A name with an underscore or a digit in it is an identifier, not a word.
_IDENTIFIER = re.compile(r"[_0-9]")


def check(draft: Draft, context: Context) -> CheckResult:
    question = draft.question.strip()
    if not question:
        return CheckResult(name=NAME, passed=False, detail="There is no question.")
    if any(p.search(question) for p in _SQL):
        return CheckResult(name=NAME, passed=False, detail="The question contains SQL. Ask it in plain words.")

    names = set(context.scope.tables)
    for columns in context.scope.tables.values():
        names |= columns
    words = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", question)}
    given = sorted(n for n in names if _IDENTIFIER.search(n) and n.lower() in words)
    if given:
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"The question names {', '.join(given[:6])}. Say what is meant in plain words, "
            "without table or column names.",
            data={"identifiers": given},
        )
    return CheckResult(name=NAME, passed=True, detail="No table name, column name or SQL.")
