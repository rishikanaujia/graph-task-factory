"""Stage 4, author: a model writes the question and the SQL for a proposal.

The author is given the proposal's intent and outline, and what the graph knows
about the outline's tables: their columns, the values of their code and
category columns as stored, and the joins to use. It returns a question in
plain words and one SELECT.

Nothing the author writes is trusted. The SQL is parsed and checked, and the
expected result is what the SQL returns when run, never anything the author
says about it.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from graph_task_factory.engine.checks.base import CheckResult, Draft
from graph_task_factory.engine.graph.store import GraphStore
from graph_task_factory.engine.llm.base import LLMClient
from graph_task_factory.engine.models import DatabaseType
from graph_task_factory.engine.stages.outline import Outline
from graph_task_factory.engine.stages.propose import Proposal

# Values listed for a column in the author's context. More than this and only
# the filtered value is shown.
VALUES_SHOWN = 30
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
    return "\n".join(lines)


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
