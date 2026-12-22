"""What the reader says about a graph, and so what the API hears: the shapes the two exchange.

The reader (`workers/reader.py`) opens graph stores and answers with these.
The API asks it over HTTP and never imports it, so the shapes live here, where
both may read them. Each is what the engine stored, field for field; nothing
is computed here but `usable`, which is the engine's own rule for whether a
join may make a task.

A figure the build did not have is None, never zero: a join that was not
measured has no overlap, and a column that was not profiled has no counts.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TableSummary(_View):
    name: str
    is_view: bool
    columns: int
    # Rows as the snapshot recorded them; None when the build had no count.
    rows: int | None
    # Columns whose values are in the graph, and how many values those are.
    indexed_columns: int
    values: int
    # Joins that touch the table, declared and found.
    joins: int


class TableList(_View):
    snapshot: str | None
    built_at: str | None
    tables: list[TableSummary]


class JoinView(_View):
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    # declared, inferred, or recorded (added by a person).
    origin: str
    # proposed, confirmed or rejected; None for a declared join nobody decided about.
    status: str | None
    # name, key name, values, or person. None for a declared join.
    evidence: str | None
    # graph, source, or "not measured".
    measured: str | None
    shared: int | None
    overlap_from: float | None
    overlap_to: float | None
    unique_from: bool | None
    unique_to: bool | None
    cardinality: str | None
    confidence: float | None
    # True when not every distinct value of both sides was looked at.
    partial: bool | None
    # Why the join may not be used, when a setting forbids it.
    blocked: str | None
    # Whether a task may be made with it: the engine's rule, applied by the reader.
    usable: bool


class JoinList(_View):
    joins: list[JoinView]


class NoteView(_View):
    table: str
    # Empty for a note on the table itself.
    column: str
    text: str
    author: str


class ColumnView(_View):
    name: str
    native_type: str
    data_type: str
    nullable: bool
    in_primary_key: bool
    role: str
    role_reason: str
    rows_read: int | None
    non_null: int | None
    distinct: int | None
    max_length: int | None
    avg_length: float | None
    sampled: bool
    indexed: bool
    not_indexed_reason: str
    # More distinct values exist than are in the graph.
    values_truncated: bool
    # Values of this column in the graph.
    values: int
    # Why it is marked as personal data ("name: email", "values: phone number", "person: marked"), or "".
    personal_data: str
    excluded: bool
    # What the rules would have marked it for, when a person said it is not personal data.
    included: str


class MeaningView(_View):
    code: str
    meaning: str


class DescribesView(_View):
    """A code column of a table linked to the column that says what its codes mean (GRF-9)."""

    code: str
    description: str
    # linked, or rejected by a person when the graph was built.
    status: str
    # How many codes the graph holds a meaning for, and the first of them (`MEANINGS_SHOWN`).
    codes: int
    meanings: list[MeaningView]


# Codes shown with their meanings, enough to see whether the description says what they mean. A guess.
MEANINGS_SHOWN = 20


class TableView(_View):
    name: str
    is_view: bool
    rows: int | None
    columns: list[ColumnView]
    joins: list[JoinView]
    notes: list[NoteView]
    # Empty for a graph built before codes were linked.
    describes: list[DescribesView] = []


class ValueRow(_View):
    # The value as it is stored in the database, and the rows that hold it.
    value: str
    rows: int


class ValuePage(_View):
    table: str
    column: str
    # Values of the column in the graph, of which this page is some.
    total: int
    offset: int
    values: list[ValueRow]


class ValueHomeView(_View):
    """One column that holds a value, with the spelling stored there."""

    table: str
    column: str
    stored: str
    rows: int
    role: str


class SearchHit(_View):
    # A value in the graph, as it is found by: lower-cased and trimmed.
    value: str
    homes: list[ValueHomeView]


class SearchResult(_View):
    query: str
    # Columns that hold exactly what was typed, whatever its case.
    exact: list[ValueHomeView]
    # Other values that hold a word of it, or a word starting with one, best first.
    similar: list[SearchHit]
