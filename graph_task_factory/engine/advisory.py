"""Advisory checks: reported with a task, never deciding it (VAL-15).

They exist for the person who reviews a task. Each returns a `CheckResult`
whose `passed` means "nothing to remark on"; a task is accepted or rejected
before they run and is not changed by them. A model failing to answer here is
recorded and costs the task nothing.

- **in_words**: a model says what the SQL returns, in plain words, so the
  reviewer can read it beside the question. The words are a model's and are
  shown as that; they are never compared by code.
- **not_trivial**: a solver shown no tables at all is asked the question. If
  its SQL returns the reference result, the question gives the tables and
  columns away, or the task needs no knowledge of the data.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from graph_task_factory.engine.checks.base import CheckResult, Context, Draft
from graph_task_factory.engine.compare import same_answer
from graph_task_factory.engine.errors import EngineError
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.solvers.run import Readable, run_written
from graph_task_factory.engine.solvers.schema import solve

IN_WORDS = "in_words"
NOT_TRIVIAL = "not_trivial"

DESCRIBER_SYSTEM = """You are shown one SQL query. Say in one or two plain sentences what it returns: which \
things, under which conditions. Say every condition. Do not mention table or column names, and do not judge \
the query."""


class Described(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(min_length=1)


def in_words(draft: Draft, describer: LLMClient) -> CheckResult:
    try:
        answer = describer.generate(system=DESCRIBER_SYSTEM, prompt=f"Query: {draft.sql}", schema=Described)
    except EngineError as e:
        return CheckResult(name=IN_WORDS, passed=False, detail=f"No description was given: {e}")
    return CheckResult(
        name=IN_WORDS,
        passed=True,
        detail=answer.description.strip(),
        data={"provider": describer.provider, "model": describer.model},
    )


def not_trivial(draft: Draft, context: Context) -> CheckResult:
    if context.solver is None or context.result is None:
        return CheckResult(name=NOT_TRIVIAL, passed=False, detail="Not checked: no solver or no reference result.")
    try:
        written = solve(context.solver, draft.question, "No tables are listed.", context.scope.database_type)
        # Checked and run where every solver's SQL is, by the same rules.
        ran = run_written(
            written,
            context.scope.database_type,
            context.connector,
            context.limits.max_result_rows,
            Readable(context.scope.tables, context.scope.personal),
        )
        if ran.result is None:
            raise EngineError(ran.problem)
        answer = ran.result
    except EngineError:
        # It could not answer without being shown the tables, which is what is hoped for.
        return CheckResult(name=NOT_TRIVIAL, passed=True, detail="A solver shown no tables could not answer.")
    if same_answer(context.result, answer):
        return CheckResult(
            name=NOT_TRIVIAL,
            passed=False,
            detail="A solver shown no tables returned the reference result: the question may give the answer away.",
            data={"sql": written},
        )
    return CheckResult(name=NOT_TRIVIAL, passed=True, detail="A solver shown no tables did not reach the result.")


def run_all(draft: Draft, context: Context, describer: LLMClient | None) -> list[CheckResult]:
    results = [not_trivial(draft, context)]
    if describer is not None:
        results.append(in_words(draft, describer))
    return results
