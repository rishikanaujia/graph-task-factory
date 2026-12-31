"""What the question must name (R17, pull request 7): the author is told the columns like one the outline returns."""

from __future__ import annotations

from pathlib import Path

from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.graph.store import ColumnFacts
from graph_task_factory.engine.stages import author as A
from graph_task_factory.engine.stages.outline import OutlineOptions, OutlineReturn, draw_outlines


def facts(column: str, **given: object) -> ColumnFacts:
    known = {"role": "name", "role_reason": "", "rows_read": 9, "non_null": 9, "distinct": 9}
    return ColumnFacts(table="FCLT_ROOMS", column=column, **{**known, **given})  # type: ignore[arg-type]


def names(returned: ColumnFacts, others: list[ColumnFacts], table: str = "FCLT_ROOMS") -> list[str]:
    return [f.column for f in A.look_alikes(returned, others, table)]


def test_a_column_is_like_those_of_its_table_sharing_a_word_of_its_name_the_most_words_first() -> None:
    """On dw, a room's BUILDING_ROOM was taken for ROOM_FULL_NAME by every solver. A word of the table's own name
    makes no column like another, nor does a word that says only how a column is stored."""
    room = facts("BUILDING_ROOM")
    others = [
        facts("ROOM_FULL_NAME"),
        facts("BUILDING_ROOM_LONG"),
        facts("ROOMS_AREA"),  # "rooms" is the table's word
        facts("AREA_CODE"),
        facts("BUILDING_CODE"),
        facts("SITE_CODE"),  # shares only "code", a word of storage
        room,
    ]
    assert names(room, others) == ["BUILDING_ROOM_LONG", "BUILDING_CODE", "ROOM_FULL_NAME"]
    assert names(facts("SITE_CODE"), others) == []


def test_a_flag_is_like_its_table_s_other_flags_first_and_never_like_an_empty_column_or_one_off_limits() -> None:
    """On dw, solvers read "quarters not yet past" as IS_FUTURE_QUARTER. Personal data and excluded columns are
    never named; nor is a column that holds nothing."""
    current = facts("IS_CURRENT_QUARTER", distinct=2)
    others = [
        facts("CURRENT_TERM"),
        facts("IS_PAST_QUARTER", distinct=2),
        facts("IS_OPEN", distinct=2),
        facts("CURRENT_OWNER", personal_data="name: name"),
        facts("CURRENT_NOTE", excluded=True),
        facts("CURRENT_EMPTY", non_null=0, distinct=0),
    ]
    assert names(current, others, "TIME_QUARTER") == ["IS_OPEN", "IS_PAST_QUARTER", "CURRENT_TERM"]


def test_at_most_a_few_look_alikes_are_named() -> None:
    """`LOOK_ALIKES_SHOWN`, by the words they share and then by name."""
    many = [facts(f"ROOM_{n}") for n in range(A.LOOK_ALIKES_SHOWN + 3)]
    assert len(names(facts("ROOM_LABEL"), many)) == A.LOOK_ALIKES_SHOWN


def test_the_author_is_told_what_the_question_must_name_with_stored_values_and_never_personal_data(
    sales_paths: tuple[Path, Path],
) -> None:
    """A customer's name returned: its reference is like it, and each is shown with stored values where the graph
    holds them; the email,
    personal data, is not named here. A column the outline also returns is not a look-alike, and an outline whose
    columns have none gets no such section."""
    with GraphStore.open(sales_paths[1]) as store:
        outline = next(o for o in draw_outlines(store, OutlineOptions(count=60)).outlines if "customers" in o.tables)
        names_returned = outline.model_copy(
            update={"returns": OutlineReturn(columns=(("customers", "customer_name"),))}
        )
        told = A.must_name(store, names_returned)
        both = outline.model_copy(
            update={"returns": OutlineReturn(columns=(("customers", "customer_name"), ("customers", "customer_ref")))}
        )
        none = outline.model_copy(update={"returns": OutlineReturn(columns=(("customers", "segment"),))})
        assert A.must_name(store, both) == "" and A.must_name(store, none) == ""
        context = A.table_context(store, names_returned)
    assert told.startswith("What the question must name:")
    assert "- customers.customer_name (values such as 'Customer Name " in told
    # A reference unique to each row is not indexed: it is named without values.
    assert told.endswith(": not customer_ref")
    assert "email" not in told and "@example.com" not in told
    assert context.endswith(told)
    assert "word what is returned so that it fits that column and none of the others" in A.AUTHOR_SYSTEM
