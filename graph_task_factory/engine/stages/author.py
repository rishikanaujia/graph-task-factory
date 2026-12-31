"""Stage 4, author: a model writes the question and the SQL for a proposal.

The author is given the proposal's intent and outline, and what the graph knows
about the outline's tables: their columns, the values of their code and
category columns as stored, and the joins to use. It returns a question in
plain words and one SELECT.

The author is also told, for each column the outline returns, groups by or
totals, the columns of its table a reader could take for it (`look_alikes`),
so that the question names what is returned in words that fit only that
column (docs/product/R17.md, pull request 7). That is a hint to the author and
decides nothing: the solvers still read the question as written.

Nothing the author writes is trusted. The SQL is parsed and checked, and the
expected result is what the SQL returns when run, never anything the author
says about it.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

from graph_task_factory.engine.checks.base import CheckResult, Draft
from graph_task_factory.engine.graph.store import ColumnFacts, GraphStore
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import DatabaseType
from graph_task_factory.engine.stages.outline import Outline
from graph_task_factory.engine.stages.propose import Proposal

# Values listed for a column in the author's context. More than this and only
# the filtered value is shown.
VALUES_SHOWN = 30
# Columns named as like one the outline returns, at most. A guess: on dw a returned column has from none to a dozen,
# and the first few, by the words they share with it, are the ones a solver took for it.
LOOK_ALIKES_SHOWN = 5
# Stored values shown beside each column in that list: enough to tell '7-105' from '105', and short.
LOOK_ALIKE_VALUES = 3
# A word of a column's name shorter than this says nothing of what it holds ("IS", "ID", "FY").
_WORD_MIN = 3
# Words that say how a column is stored, not what it is about; two columns sharing only one are not alike. Naming
# conventions of databases in general, as `outline.py` reads labels, never of one schema.
_STORAGE_WORDS = frozenset({"key", "code", "name", "desc", "description", "type", "num", "number", "date", "flag"})
DIALECT_NAMES = {DatabaseType.MYSQL: "MySQL", DatabaseType.POSTGRESQL: "PostgreSQL", DatabaseType.SQLITE: "SQLite"}

AUTHOR_SYSTEM = """You write one task for people who query a database: a question in plain words, and the one \
SQL SELECT that answers it exactly.

The question:
- Ask what a person who uses this data would ask. One or two sentences.
- Never use a table name or a column name. Say "the department", not DEPARTMENT_CODE.
- Say every condition the query applies, and what is returned. Leave nothing for the reader to guess.
- Do not explain how to compute the answer.

The SQL:
- Dialect: {dialect}. One SELECT. Use only the tables and columns listed, spelled exactly as listed.
- Follow the outline: its tables, its joins on the columns given, its filters, and what it returns.
- Compare a filtered column with the stored value exactly as given, in quotes.
- Write a list of values as column IN (...) holding exactly the values given; a value left out as \
column <> 'value'.
- For a flag, the question says what the flag means ("offered in the fall"), never its stored value.
- When the outline says what a code means, the question says the meaning ("unknown"), never the code; \
the SQL compares the column with the code as given.
- Join only on the column pairs given. Add no other table.
- Return every figure the outline names for each group, the first one first.
- When you are told the columns like one the outline returns, word what is returned so that it fits that \
column and none of the others: a reader sees them all.
- When the outline keeps only the groups of at least N rows, write HAVING COUNT(*) >= N, with N as given.
- When the outline keeps "the N highest", ORDER BY the total descending and add a second ORDER BY column so the
  order is fixed, then LIMIT N.
- Use no function that reads the clock or gives a random number."""


class Written(BaseModel):
    """The author's answer."""

    model_config = ConfigDict(extra="forbid")
    # As long as a person's edit may be: a model's answer is held to no more than a person's.
    question: str = Field(min_length=1, max_length=4000)
    sql: str = Field(min_length=1, max_length=20000)


def table_context(store: GraphStore, outline: Outline, hide_personal_names: bool = False) -> str:
    """What the author is told about the outline's tables: columns, stored values and joins."""
    schema = {t.name: t for t in store.read_schema().tables}
    filtered = {(f.table, f.column) for f in outline.filters}
    lines = []
    for name in outline.tables:
        table = schema[name]
        types = {c.name: c.native_type for c in table.columns}
        lines.append(f"Table {name}:")
        for fact in store.column_facts(name):
            if fact.personal_data and hide_personal_names:
                # Not named at all: the workspace keeps these columns' names from the model.
                continue
            if fact.off_limits:
                # Named so that a join on it can be written; its values are never shown (GEN-12).
                why = "personal data" if fact.personal_data else "excluded"
                lines.append(f"  {fact.column} {types.get(fact.column, '')} ({why}: join on it only)")
                continue
            line = f"  {fact.column} {types.get(fact.column, '')}"
            if fact.indexed and (fact.role == "category" or (name, fact.column) in filtered):
                values = [v for v, _ in store.values_of(name, fact.column)]
                if len(values) <= VALUES_SHOWN:
                    line += " values: " + ", ".join(repr(v) for v in values)
            lines.append(line)
    named = must_name(store, outline)
    if named:
        lines += ["", named]
    return "\n".join(lines)


def _words(name: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", name.lower()) if len(w) >= _WORD_MIN and w not in _STORAGE_WORDS}


def look_alikes(returned: ColumnFacts, others: list[ColumnFacts], table: str) -> list[ColumnFacts]:
    """The columns of a returned column's table a reader could take for it: those sharing a word of its name, not a
    word of the table's name (every column of TIME_QUARTER is about quarters) and not one that says only how it is
    stored (`_STORAGE_WORDS`), and, for a flag, the table's other flags. Never an empty column or one off limits.
    For a flag, the other flags first; then those sharing the most words, then by name; at most
    `LOOK_ALIKES_SHOWN`."""
    own = _words(returned.column) - _words(table)
    flag = returned.distinct == 2
    found = []
    for other in others:
        if other.column == returned.column or other.off_limits or not other.non_null:
            continue
        shared = len(own & _words(other.column))
        both_flags = flag and other.distinct == 2
        if shared or both_flags:
            found.append((not both_flags, -shared, other.column, other))
    return [other for *_, other in sorted(found)[:LOOK_ALIKES_SHOWN]]


def must_name(store: GraphStore, outline: Outline) -> str:
    """What the author is told about the columns the outline returns, groups by or totals: for each with look-alikes,
    a few of its stored values and theirs. Empty when none has any. A column off limits is never among them, so
    personal data is neither named nor shown here."""
    r = outline.returns
    wanted = list(r.columns) + [m for m in (r.measure, r.second.measure if r.second else None) if m is not None]
    returned = list(dict.fromkeys(wanted))
    facts = {t: store.column_facts(t) for t in dict.fromkeys(t for t, _ in returned)}
    lines = []
    for table, column in returned:
        mine = next((f for f in facts[table] if f.column == column), None)
        if mine is None:
            continue
        alike = [f for f in look_alikes(mine, facts[table], table) if (table, f.column) not in returned]
        if alike:
            said = ", ".join(f"{f.column}{_some_values(store, f)}" for f in alike)
            lines.append(f"- {table}.{column}{_some_values(store, mine)}: not {said}")
    if not lines:
        return ""
    head = (
        "What the question must name: the outline returns these columns, and a reader also sees the columns like them."
    )
    return "\n".join([head + " Word each so that it fits that column and none of the others.", *lines])


def _some_values(store: GraphStore, fact: ColumnFacts) -> str:
    """A few of a column's stored values, as ` (values such as 'a', 'b')`; nothing for one not indexed."""
    if not fact.indexed or fact.off_limits:
        return ""
    values = [v for v, _ in store.values_of(fact.table, fact.column)[:LOOK_ALIKE_VALUES]]
    return f" (values such as {', '.join(repr(v) for v in values)})" if values else ""


def author_prompt(proposal: Proposal, context: str, earlier: list[tuple[Draft, CheckResult]]) -> str:
    parts = [
        f"What the person wants to know: {proposal.intent}",
        f"Outline: {proposal.outline.describe()}",
        context,
    ]
    for number, (draft, failed) in enumerate(earlier, 1):
        parts.append(
            f"Attempt {number} was refused.\nQuestion: {draft.question}\nSQL: {draft.sql}\nProblem: {failed.detail}"
        )
    if earlier:
        parts.append("Write the task again with the problem fixed.")
    return "\n\n".join(parts)


def write(
    author: LLMClient,
    proposal: Proposal,
    context: str,
    database_type: DatabaseType,
    earlier: list[tuple[Draft, CheckResult]],
) -> Draft:
    """Ask the author for a task. Raises `LLMError` when it gives no usable answer."""
    answer = author.generate(
        system=AUTHOR_SYSTEM.format(dialect=DIALECT_NAMES[database_type]),
        prompt=author_prompt(proposal, context, earlier),
        schema=Written,
    )
    return Draft(question=answer.question.strip(), sql=answer.sql.strip().rstrip(";").strip())
