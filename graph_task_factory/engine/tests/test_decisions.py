"""What a person decided about a graph, applied by the build: it outranks inference, and nothing else changes."""

from __future__ import annotations

from pathlib import Path

import pytest

from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import BuildOptions, BuildReport, GraphStore, build_graph
from graph_task_factory.engine.graph.decisions import Decisions, Note, pair
from graph_task_factory.engine.graph.store import usable_join
from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.engine.stages.author import table_context
from graph_task_factory.engine.stages.outline import OutlineOptions, draw_outlines
from graph_task_factory.engine.stages.propose import designer_prompt
from graph_task_factory.engine.stages.validate import scope_from_store

DEPT = pair(("courses", "dept_code"), ("departments", "dept_code"))
NAMES = pair(("members", "full_name"), ("alumni", "full_name"))
DECLARED = pair(("child", "pid"), ("parent", "pid"))
UNRELATED = pair(("offerings", "term"), ("courses", "title"))


def build(settings: ConnectionSettings, path: Path, **options: object) -> tuple[BuildReport, GraphStore]:
    with connect(settings) as connector:
        report = build_graph(connector, path, "test", BuildOptions(**options))  # type: ignore[arg-type]
    return report, GraphStore.open(path)


def join_between(store: GraphStore, columns: frozenset) -> dict | None:
    found = [
        j
        for j in store.joins()
        if pair((j["from_table"], j["from_column"]), (j["to_table"], j["to_column"])) == columns
    ]
    assert len(found) <= 1
    return found[0] if found else None


def joins_drawn(store: GraphStore) -> set[frozenset]:
    drawn = draw_outlines(store, OutlineOptions(count=200, max_joins=3, allow_many_to_many=True))
    return {pair((j.from_table, j.from_column), (j.to_table, j.to_column)) for o in drawn.outlines for j in o.joins}


def trusted(store: GraphStore) -> set[frozenset]:
    return {pair(j.many, j.one) for j in scope_from_store(store).joins}


def test_with_no_decisions_the_strong_join_is_used_and_the_weak_one_is_not_kept(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """The starting point the other tests change: what inference alone does with these pairs."""
    report, store = build(school_settings, tmp_path / "g")
    with store:
        strong = join_between(store, DEPT)
        assert strong is not None and (strong["origin"], strong["status"]) == ("inferred", "proposed")
        assert usable_join(strong, 0.8) and DEPT in joins_drawn(store) and DEPT in trusted(store)
        assert join_between(store, NAMES) is None, "two name columns with almost nothing in common"
        assert join_between(store, DECLARED)["status"] is None
    assert (report.joins_confirmed, report.joins_rejected, report.joins_recorded, report.joins_blocked) == (0, 0, 0, 0)
    assert report.decisions_not_applied == () and report.notes_written == 0


def test_a_rejected_join_is_kept_as_rejected_and_never_makes_or_passes_a_task(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """Every value matches and the build would trust it. A person said no: it is recorded, and used nowhere."""
    report, store = build(school_settings, tmp_path / "g", decisions=Decisions(rejected_joins=frozenset({DEPT})))
    with store:
        join = join_between(store, DEPT)
        assert join is not None and join["status"] == "rejected" and join["confidence"] >= 0.8
        assert not usable_join(join, 0.8)
        assert DEPT not in joins_drawn(store) and DEPT not in trusted(store)
    assert report.joins_rejected == 1


def test_a_confirmed_join_is_kept_and_used_however_little_the_data_supports_it(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """Inference would drop it. A person said yes: it is kept with what was measured, and it may make tasks."""
    report, store = build(school_settings, tmp_path / "g", decisions=Decisions(confirmed_joins=frozenset({NAMES})))
    with store:
        join = join_between(store, NAMES)
        assert join is not None and (join["origin"], join["status"]) == ("inferred", "confirmed")
        assert join["confidence"] < 0.3 and join["shared"] == 2, "what was measured is recorded, not improved"
        assert usable_join(join, 0.8) and NAMES in trusted(store) and NAMES in joins_drawn(store)
    assert report.joins_confirmed == 1 and report.joins_trusted >= 1


def test_a_join_a_person_adds_is_measured_and_recorded_as_theirs(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """Nothing proposed these two columns and they share no value. It is recorded as a person's, with that figure."""
    report, store = build(school_settings, tmp_path / "g", decisions=Decisions(added_joins=frozenset({UNRELATED})))
    with store:
        join = join_between(store, UNRELATED)
        assert join is not None and (join["origin"], join["status"], join["evidence"]) == (
            "recorded",
            "confirmed",
            "person",
        )
        assert join["shared"] == 0 and join["overlap_from"] == 0 and join["measured"] in ("graph", "source")
        assert usable_join(join, 0.8)
    assert report.joins_recorded == 1 and report.joins_confirmed == 1


def test_a_join_that_cannot_be_measured_is_kept_without_figures(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """The query cap is reached before the pair: the join a person added is still recorded, and nothing is made up."""
    added = pair(("members", "member_ref"), ("alumni", "alum_ref"))
    report, store = build(
        school_settings, tmp_path / "g", decisions=Decisions(added_joins=frozenset({added})), max_queries=24
    )
    with store:
        join = join_between(store, added)
    assert "the cap of 24 queries to the source" in report.caps_reached
    assert join is not None and join["measured"] == "not measured"
    assert (join["overlap_from"], join["overlap_to"], join["confidence"]) == (None, None, None)
    assert (join["status"], join["cardinality"]) == ("confirmed", "one_to_one")


def test_a_person_can_reject_a_join_the_database_declares(tmp_path: Path, school_settings: ConnectionSettings) -> None:
    """A foreign key nobody should follow: it stays in the graph as declared and rejected, and is not used."""
    _, plain = build(school_settings, tmp_path / "plain")
    with plain:
        assert DECLARED in joins_drawn(plain) and DECLARED in trusted(plain)
    report, store = build(school_settings, tmp_path / "g", decisions=Decisions(rejected_joins=frozenset({DECLARED})))
    with store:
        join = join_between(store, DECLARED)
        assert (join["origin"], join["status"]) == ("declared", "rejected")
        assert DECLARED not in joins_drawn(store) and DECLARED not in trusted(store)
    assert report.joins_rejected == 1


def test_where_two_decisions_disagree_the_cautious_one_holds(
    tmp_path: Path, school_settings: ConnectionSettings, people_settings: ConnectionSettings
) -> None:
    """Confirmed and rejected is rejected; excluded holds over included and marked; marked holds over included."""
    both = Decisions(confirmed_joins=frozenset({DEPT}), added_joins=frozenset({DEPT}), rejected_joins=frozenset({DEPT}))
    _, store = build(school_settings, tmp_path / "joins", decisions=both)
    with store:
        assert join_between(store, DEPT)["status"] == "rejected"

    email, region = ("people", "email"), ("people", "region")
    columns = Decisions(
        excluded_columns=frozenset({email}),
        included_columns=frozenset({email, region}),
        marked_columns=frozenset({email, region}),
    )
    _, store = build(people_settings, tmp_path / "columns", decisions=columns)
    with store:
        facts = {f.column: f for f in store.column_facts("people")}
    assert facts["email"].excluded and not facts["email"].personal_data and not facts["email"].indexed
    assert facts["region"].personal_data == "person: marked" and not facts["region"].indexed


def test_an_excluded_column_is_not_read_and_no_task_uses_it(
    tmp_path: Path, people_settings: ConnectionSettings
) -> None:
    """Its values are not asked of the database or indexed; outlines, the author and the scope check leave it alone."""
    plain_report, plain = build(people_settings, tmp_path / "plain")
    with plain:
        assert any(h.column == "segment" for h in plain.find_value("ENT"))
    excluded = Decisions(excluded_columns=frozenset({("people", "segment")}))
    report, store = build(people_settings, tmp_path / "g", decisions=excluded)
    with store:
        fact = next(f for f in store.column_facts("people") if f.column == "segment")
        assert (fact.excluded, fact.indexed, fact.not_indexed_reason) == (True, False, "excluded by a person")
        assert fact.off_limits and fact.role == "category", "its role is still what the profile says"
        assert not any(h.column == "segment" for h in store.find_value("ENT"))
        drawn = draw_outlines(store, OutlineOptions(count=200))
        used = {(f.table, f.column) for o in drawn.outlines for f in o.filters}
        used |= {c for o in drawn.outlines for c in o.returns.columns}
        assert drawn.outlines and ("people", "segment") not in used
        assert ("people", "segment") in scope_from_store(store).personal
        about_people = next(o for o in drawn.outlines if "people" in o.tables)
        assert "segment TEXT (excluded: join on it only)" in table_context(store, about_people)
    assert report.columns_excluded == 1 and report.queries < plain_report.queries


def test_a_person_can_include_a_column_the_rules_mark_and_mark_one_they_miss(
    tmp_path: Path, people_settings: ConnectionSettings
) -> None:
    """email is marked by its name; a person includes it and it is a column like any other. region is not marked;
    a person marks it and its values leave the graph."""
    plain_report, plain = build(people_settings, tmp_path / "plain")
    with plain:
        before = {f.column: f for f in plain.column_facts("people")}
    assert before["email"].personal_data == "name: email" and before["region"].indexed

    decided = Decisions(
        included_columns=frozenset({("people", "email")}), marked_columns=frozenset({("people", "region")})
    )
    report, store = build(people_settings, tmp_path / "g", decisions=decided)
    with store:
        after = {f.column: f for f in store.column_facts("people")}
        assert after["email"].personal_data == "" and after["email"].included == "name: email"
        # Treated as any other column from here on: its role is identifier, and identifiers are not indexed.
        assert (after["email"].role, after["email"].not_indexed_reason) == ("identifier", "role is identifier")
        assert not after["email"].off_limits
        assert (after["region"].personal_data, after["region"].indexed) == ("person: marked", False)
        assert after["region"].not_indexed_reason == "marked as personal data" and after["region"].off_limits
        assert store.values_of("people", "region") == []
    assert (report.personal_by_person, report.columns_included) == (1, 1)
    assert report.personal_by_name == plain_report.personal_by_name - 1


def test_a_marked_column_may_be_a_join_key_unless_the_workspace_says_not(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """Marked, the join is still found: values are compared inside the database. With the setting off, it is not;
    a declared key on a marked column is blocked; and a join a person confirmed is kept all the same."""
    marked = Decisions(marked_columns=frozenset({("courses", "dept_code"), ("child", "pid")}))
    report, store = build(school_settings, tmp_path / "allowed", decisions=marked)
    with store:
        join = join_between(store, DEPT)
        assert join is not None and join["measured"] == "source" and usable_join(join, 0.8)
    assert report.joins_blocked == 0

    report, store = build(school_settings, tmp_path / "forbidden", decisions=marked, personal_data_join_keys=False)
    with store:
        assert join_between(store, DEPT) is None
        declared = join_between(store, DECLARED)
        assert "personal data" in declared["blocked"] and not usable_join(declared, 0.8)
        assert DECLARED not in joins_drawn(store) and DECLARED not in trusted(store)
    assert report.joins_blocked == 2

    vouched = Decisions(marked_columns=marked.marked_columns, confirmed_joins=frozenset({DEPT, DECLARED}))
    report, store = build(school_settings, tmp_path / "vouched", decisions=vouched, personal_data_join_keys=False)
    with store:
        assert join_between(store, DEPT)["status"] == "confirmed"
        assert join_between(store, DECLARED)["status"] == "confirmed" and not join_between(store, DECLARED)["blocked"]
    assert report.joins_blocked == 0 and report.joins_confirmed == 2


def test_notes_are_written_into_the_graph_and_given_to_the_designer(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """A note on a table and one on a column are read back, and are part of what the designer is asked with."""
    notes = (
        Note(
            table="courses",
            text="  One row for each course ever offered, retired ones included.  ",
            author="ada@example.com",
        ),
        Note(table="courses", column="is_active", text="N means retired."),
        Note(table="teams", text="Sports teams, not project teams."),
        Note(table="courses", column="title", text="   "),
    )
    report, store = build(school_settings, tmp_path / "g", decisions=Decisions(notes=notes))
    with store:
        assert store.notes(["courses"]) == [
            {
                "table": "courses",
                "column": "",
                "text": "One row for each course ever offered, retired ones included.",
                "author": "ada@example.com",
            },
            {"table": "courses", "column": "is_active", "text": "N means retired.", "author": ""},
        ]
        assert len(store.notes()) == 3 and store.notes(["alumni"]) == []
        outline = next(o for o in draw_outlines(store, OutlineOptions(count=200)).outlines if "courses" in o.tables)
        prompt = designer_prompt(outline, store.notes(outline.tables))
    assert "Notes people who know this database wrote" in prompt
    assert "- courses: One row for each course ever offered, retired ones included." in prompt
    assert "- courses.is_active: N means retired." in prompt
    assert designer_prompt(outline, []) == f"Outline: {outline.describe()}", "with no notes the prompt is as it was"
    assert report.notes_written == 3, "an empty note is not a note"


def test_a_decision_with_nothing_to_apply_to_is_reported_and_harms_nothing(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """A column that was dropped from the database, a join to it, a note on a table that is gone: each is said."""
    gone = ("courses", "credits")
    decided = Decisions(
        added_joins=frozenset({pair(gone, ("departments", "dept_code"))}),
        excluded_columns=frozenset({gone}),
        marked_columns=frozenset({("nowhere", "x")}),
        notes=(Note(table="nowhere", text="A table that is gone."),),
    )
    report, store = build(school_settings, tmp_path / "g", decisions=decided)
    with store:
        assert join_between(store, DEPT) is not None
    assert sorted(report.decisions_not_applied) == [
        "a join between courses.credits and departments.dept_code",
        "a mark on nowhere.x",
        "a note on nowhere",
        "an exclusion of courses.credits",
    ]
    assert (report.columns_excluded, report.joins_recorded, report.notes_written) == (0, 0, 0)


def test_a_store_of_the_format_before_decisions_is_refused(tmp_path: Path, school_settings: ConnectionSettings) -> None:
    """Stores written before joins carried a person's decision are not half-read: they are built again."""
    from graph_task_factory.engine.errors import GraphError
    from graph_task_factory.engine.graph import store as store_module

    _, store = build(school_settings, tmp_path / "g")
    store.close()
    assert store_module.FORMAT == 5
    original = store_module.FORMAT
    try:
        store_module.FORMAT = 4
        with pytest.raises(GraphError, match="not a format 4 graph"):
            GraphStore.open(tmp_path / "g")
    finally:
        store_module.FORMAT = original


def test_a_note_on_a_marked_column_is_kept_from_the_designer_when_names_are_kept_from_the_models(
    tmp_path: Path, school_settings: ConnectionSettings
) -> None:
    """A person marks a column as personal data and writes a note on it. With names sent to the models, the
    designer is given the note. With names kept from them it is not: the note names the column. A note on
    the table itself is given either way."""
    from graph_task_factory.engine.llm import ScriptedLLM
    from graph_task_factory.engine.stages.propose import Intent, propose

    marked = ("courses", "title")
    notes = (
        Note(table="courses", text="One row for each course."),
        Note(table="courses", column="title", text="Holds the tutor's own name for some courses."),
    )
    decided = Decisions(notes=notes, marked_columns=frozenset({marked}))
    _, store = build(school_settings, tmp_path / "g", decisions=decided)
    with store:
        assert any(f.off_limits for f in store.column_facts("courses") if f.column == "title")

        def prompts(hide: bool) -> str:
            designer = ScriptedLLM(
                [Intent(title="T", intent="Something a person would ask.", would_anyone_ask=True)] * 400
            )
            propose(store, designer, OutlineOptions(count=100, hide_personal_names=hide))
            return "\n".join(call.prompt for call in designer.calls if "courses" in call.prompt)

        sent, kept = prompts(False), prompts(True)
    assert "- courses: One row for each course." in sent and "- courses: One row for each course." in kept
    assert "tutor's own name" in sent
    assert "tutor's own name" not in kept and "courses.title" not in kept
