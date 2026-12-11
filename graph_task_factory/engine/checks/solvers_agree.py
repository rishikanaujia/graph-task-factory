"""Check 8: independent solvers, given only the question, reach the reference result.

This is the only automatic evidence that a question means its SQL. Everything
before it shows the SQL is valid; none of it shows the SQL answers the question
that was written. Here a model that has never seen the reference SQL is given
the question and a set of tables, writes its own SQL, and that SQL is run. What
decides the check is the comparison of results, not anything a model says.

Three outcomes:

- **agreed**: enough runs returned the reference result, and no other result
  was returned by more than one run. The question was enough to find the answer.
- **ambiguous**: two or more runs returned the same result, and it is not the
  reference's. The question can be read another way. Rejected.
- **unsolved**: too few runs returned the reference result, and they did not
  agree on another. Either the question does not lead to the SQL, or it is too
  hard for this solver. Rejected, because it cannot be vouched for.

What it does not prove. Solvers can share a mistake with the author, most of
all when they are the same model, so agreement is evidence and not proof; the
product never calls a task correct because of it. The solver here is also shown
a limited set of tables (the task's and distractors), not the whole scope,
which the evidence records.

A failure here is not sent back to the author. Rewording a question until the
solvers agree would fit the task to the solvers.
"""

from __future__ import annotations

from collections import Counter

from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.compare import rows_key, same_answer
from graph_task_factory.engine.solvers.run import Readable, ask_and_run

NAME = "solvers_agree"


def _fingerprint(result) -> str:  # noqa: ANN001
    """A value equal for two results with the same rows, to see whether two solver runs agree with each other."""
    return str(sorted((repr(row), n) for row, n in rows_key(result).items()))


def check(draft: Draft, context: Context) -> CheckResult:
    if context.solver is None:
        return CheckResult(name=NAME, passed=False, detail="No solver is configured, so the question cannot be tested.")
    if context.result is None:
        return CheckResult(name=NAME, passed=False, detail="The reference SQL has no result to compare with.")
    limits, scope = context.limits, context.scope
    runs: list[dict[str, object]] = []
    rivals: Counter[str] = Counter()
    matched = 0
    for number in range(1, limits.solver_runs + 1):
        record: dict[str, object] = {"run": number, "provider": context.solver.provider, "model": context.solver.model}
        runs.append(record)
        run = ask_and_run(
            context.solver,
            draft.question,
            context.solver_schema,
            scope.database_type,
            context.connector,
            limits.max_result_rows,
            Readable(scope.tables, scope.personal),
        )
        if run.sql:
            record["sql"] = run.sql
        if run.result is None:
            record["outcome"] = run.problem
            continue
        answer = run.result
        how = same_answer(context.result, answer)
        if how:
            matched += 1
            record["outcome"] = "matches" if how == "exact" else "matches (other columns or repeated rows)"
        else:
            record["outcome"] = "a different result"
            if answer.rows and not answer.truncated:
                rivals[_fingerprint(answer)] += 1

    rival = max(rivals.values(), default=0)
    data = {"runs": runs, "matched": matched, "required": limits.solvers_required, "shown": context.solver_shown}
    if rival >= 2:
        return CheckResult(
            name=NAME,
            passed=False,
            detail=f"{rival} of {limits.solver_runs} solver runs agreed on a result that is not the reference's: "
            "the question can be read another way.",
            data={**data, "outcome": "ambiguous"},
        )
    if matched >= limits.solvers_required:
        return CheckResult(
            name=NAME,
            passed=True,
            detail=f"{matched} of {limits.solver_runs} solver runs, given only the question, returned the "
            "reference result.",
            data={**data, "outcome": "agreed"},
        )
    return CheckResult(
        name=NAME,
        passed=False,
        detail=f"Only {matched} of {limits.solver_runs} solver runs returned the reference result "
        f"({limits.solvers_required} needed), so the task cannot be vouched for.",
        data={**data, "outcome": "unsolved"},
    )
