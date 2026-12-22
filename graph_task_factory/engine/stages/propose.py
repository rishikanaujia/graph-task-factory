"""Stage 3, propose: outlines from the graph, each turned into what a person would ask.

The outline decides what a task is about: its tables, joins, filters and what
is returned are chosen by code from the graph (`outline.py`). A model, the
designer, is asked only to say what someone would want to know that the
outline answers, and whether anyone would. It cannot add a table, change a
join or pick a value.

Given a connection, each outline is first tried against the database
(`trial.py`): one whose own query returns nothing, or holds a condition that
changes nothing, is dropped before the designer is asked about it.

A proposal is not a task. It has no question and no SQL yet; those are written
and checked by the next stages.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from pydantic import BaseModel, ConfigDict, Field

from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.graph.store import GraphStore
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.stages.outline import DrawResult, Outline, OutlineOptions, draw_outlines
from graph_task_factory.engine.stages.trial import Trying, try_outline

# Outlines drawn for each proposal wanted, so that refusals can be replaced
# without drawing again.
OVERDRAW = 2
# ...and when outlines are tried first, enough for the trial to drop about half of them as well: it kept 60 of 120
# drawn from the shipped sample (docs/product/R17.md). A guess for other databases.
TRIED_OVERDRAW = 5
# After this many designer calls in a row fail, the model is taken to be
# unusable and proposing stops: the remaining calls would fail the same way.
STOP_AFTER_FAILURES = 3

DESIGNER_SYSTEM = """You are given the outline of a database query: the tables it reads, how they are \
joined, the values it filters on and what it returns. Say what a person who uses this data would want \
to know that this outline answers.

Rules:
- Write the intent in plain words, as that person would think of it. One or two sentences.
- Never use a table name or a column name. Say "the department", not DEPARTMENT_CODE.
- Say a filtered value as a person would say it when its meaning is plain; otherwise keep it as given.
- Keep every part of the outline: every filter and what is returned. Add nothing that is not in it.
- Set would_anyone_ask to false when nobody would want this: for example a count grouped by a column that
  only records how the data was loaded, or a filter on a value that means nothing. Say why in reason.
- title is a short label for the task, a few words, with no table or column name."""


class Intent(BaseModel):
    """The designer's answer for one outline."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    intent: str = Field(min_length=1, max_length=4000)
    would_anyone_ask: bool
    reason: str = ""


class Proposal(BaseModel):
    """An outline with the intent a person would have. Not yet a task."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    outline: Outline
    title: str
    intent: str


@dataclass
class ProposeResult:
    proposals: list[Proposal] = field(default_factory=list)
    # Outlines the designer said nobody would ask, with its reason.
    refused: list[tuple[Outline, str]] = field(default_factory=list)
    # Outlines for which the designer gave no usable answer, with the error.
    failed: list[tuple[Outline, str]] = field(default_factory=list)
    # Whether outlines were tried against the database, and those the trial dropped, with why.
    tried: bool = False
    dropped: list[tuple[Outline, str]] = field(default_factory=list)
    drawn: DrawResult = field(default_factory=DrawResult)
    # The model that worded the intents, for the run's record (MOD-8).
    provider: str = ""
    model: str = ""
    # Set when proposing stopped early because the model kept failing.
    stopped: str = ""


def designer_prompt(outline: Outline, notes: list[dict] | None = None) -> str:
    """The outline in words, followed by what people noted about its tables and columns."""
    prompt = f"Outline: {outline.describe()}"
    if notes:
        said = "\n".join(f"- {n['table']}{'.' + n['column'] if n['column'] else ''}: {n['text']}" for n in notes)
        prompt += f"\n\nNotes people who know this database wrote about these tables:\n{said}"
    return prompt


def propose(
    store: GraphStore,
    designer: LLMClient,
    options: OutlineOptions | None = None,
    skip: frozenset[str] = frozenset(),
    trying: Trying | None = None,
) -> ProposeResult:
    """Up to `options.count` proposals from a graph store.

    More outlines than wanted are drawn, and the designer is asked about them
    in order until enough are accepted. An outline it refuses, or gives no
    usable answer for, is recorded and left out. With `trying`, each outline is
    first tried against the database, and one the trial drops is recorded with
    why and never shown to the designer.
    """
    options = options or OutlineOptions()
    wanted = options.count
    if trying is not None:
        options = replace(options, floors_beside_filters=True)
    overdraw = TRIED_OVERDRAW if trying is not None else OVERDRAW
    drawn = draw_outlines(store, replace(options, count=wanted * overdraw), skip)
    result = ProposeResult(drawn=drawn, provider=designer.provider, model=designer.model, tried=trying is not None)
    # With marked columns' names kept from the models, a note a person wrote on such a column is kept
    # from them too: it names the column, and says something of what is in it.
    hidden = (
        {(f.table, f.column) for f in store.column_facts() if f.off_limits} if options.hide_personal_names else set()
    )

    def unsaid(note: dict) -> bool:
        return (note["table"], note["column"]) in hidden

    failures_in_a_row = 0
    for drawn_outline in drawn.outlines:
        if len(result.proposals) >= wanted:
            break
        outline = drawn_outline
        if trying is not None:
            tried = try_outline(drawn_outline, trying)
            if tried.outline is None:
                result.dropped.append((drawn_outline, tried.reason))
                continue
            outline = tried.outline
        try:
            prompt = designer_prompt(outline, [n for n in store.notes(outline.tables) if not unsaid(n)])
            answer = designer.generate(system=DESIGNER_SYSTEM, prompt=prompt, schema=Intent)
        except LLMError as e:
            result.failed.append((outline, str(e)))
            failures_in_a_row += 1
            if failures_in_a_row >= STOP_AFTER_FAILURES:
                result.stopped = f"the designer failed {STOP_AFTER_FAILURES} times in a row: {e}"
                break
            continue
        failures_in_a_row = 0
        if not answer.would_anyone_ask:
            result.refused.append((outline, answer.reason or "no reason given"))
            continue
        result.proposals.append(Proposal(outline=outline, title=answer.title.strip(), intent=answer.intent.strip()))
    return result
