"""Grounding: a question's words lead to stored values, their tables and the joins between them, with no model."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from graph_task_factory.engine import cli
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.graph import GraphStore, build_graph
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.solvers.grounding import describe, find_values, ground, tables_by_name

DEPARTMENTS = [
    ("EE", "Electrical Eng & Computer Sci"),
    ("CS", "Computer Science and Engineering"),
    ("HX", "Harvard Cross-Enrollment Prog"),
    ("MA", "Mathematics"),
    ("DM", "Department of Mathematics"),
    ("PH", "Physics"),
]
TERMS = ["Summer Term 2012", "Fall Term 2012", "Spring Term 2013"]


@pytest.fixture
def campus(tmp_path: Path) -> Path:
    """A graph store of a small campus database whose department names are abbreviated as warehouses abbreviate them.

    subjects -> departments on dept_code. `staff` also holds department names, and an email column.
    """
    db = tmp_path / "campus.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE departments (dept_code TEXT, dept_name TEXT);"
        "CREATE TABLE subjects (subject_ref TEXT, dept_code TEXT, offer_dept_name TEXT, term_description TEXT);"
        "CREATE TABLE staff (staff_ref TEXT, department_name TEXT, email TEXT);"
        "CREATE TABLE rooms (room_ref TEXT, kind TEXT);"
    )
    conn.executemany("INSERT INTO departments VALUES (?,?)", DEPARTMENTS)
    conn.executemany(
        "INSERT INTO subjects VALUES (?,?,?,?)",
        [(f"S{i:03d}", DEPARTMENTS[i % 6][0], DEPARTMENTS[i % 6][1], TERMS[i % 3]) for i in range(180)],
    )
    conn.executemany(
        "INSERT INTO staff VALUES (?,?,?)",
        [(f"P{i:03d}", DEPARTMENTS[i % 4][1], f"harvard{i}@example.com") for i in range(80)],
    )
    conn.executemany("INSERT INTO rooms VALUES (?,?)", [(f"R{i:03d}", "Lab" if i % 2 else "Office") for i in range(40)])
    conn.commit()
    conn.close()
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector:
        build_graph(connector, tmp_path / "g", "campus")
    return tmp_path / "g"


def values(store: GraphStore, question: str) -> dict[str, str]:
    return {m.value: m.how for m in find_values(store, question)[0]}


def test_a_value_named_exactly_is_found_whatever_its_case(campus: Path) -> None:
    """A run of the question's words that is a stored value, in any case, with every column that holds it."""
    with GraphStore.open(campus) as store:
        matches, _ = find_values(store, "How many subjects ran in the SUMMER TERM 2012?")
    (match,) = matches
    assert (match.value, match.how, match.coverage) == ("summer term 2012", "exact", 1.0)
    assert {(h.table, h.column, h.stored) for h in match.homes} == {
        ("subjects", "term_description", "Summer Term 2012")
    }


def test_a_value_abbreviated_in_the_data_is_found_by_its_words(campus: Path) -> None:
    """ "Program" finds a stored "Prog", and the hyphen in the data does not matter."""
    with GraphStore.open(campus) as store:
        found = values(store, "How many subjects did the Harvard Cross Enrollment Program offer?")
    assert found == {"harvard cross-enrollment prog": "words"}


def test_the_abbreviated_value_wins_over_a_longer_one_that_shares_whole_words(campus: Path) -> None:
    """Full-text search alone ranks "Computer Science and Engineering" first; what the question accounts for decides."""
    with GraphStore.open(campus) as store:
        found = find_values(store, "List subjects of Electrical Engineering and Computer Science")[0]
    assert found[0].value == "electrical eng & computer sci" and found[0].how == "words"
    assert found[0].coverage == 1.0


def test_one_shared_word_is_not_a_reference_to_a_longer_value(campus: Path) -> None:
    """ "Harvard" alone does not find "Harvard Cross-Enrollment Prog", and "term" alone finds no term."""
    with GraphStore.open(campus) as store:
        assert values(store, "Which staff studied at Harvard last term?") == {}


def test_a_single_word_is_still_found_when_two_words_pointed_at_a_longer_value(campus: Path) -> None:
    """ "Mathematics department" finds "Department of Mathematics" by its words, and "Mathematics" exactly too."""
    with GraphStore.open(campus) as store:
        found = values(store, "How many subjects does the Mathematics department offer?")
    assert found == {"department of mathematics": "words", "mathematics": "exact"}


def test_a_value_named_twice_is_one_reference(campus: Path) -> None:
    """The same value twice in a question is listed once."""
    with GraphStore.open(campus) as store:
        assert list(values(store, "Is Physics popular? Count Physics subjects.")) == ["physics"]


def test_punctuation_in_a_question_is_never_read_as_search_syntax(campus: Path) -> None:
    """Brackets, quotes, operators and non-Latin text: no error, and the value among them is still found."""
    with GraphStore.open(campus) as store:
        found = values(store, 'What\'s (weird) "Physics" AND OR NOT + - ~ * [x] {y} ^2 émigré 数学?')
        assert found == {"physics": "exact"}
        assert store.search_values(["and", "(", "a*b", ""]) == []


def test_values_of_a_personal_data_column_are_never_found(campus: Path) -> None:
    """The email column holds "harvard…" addresses; they are not indexed, so grounding cannot return them."""
    with GraphStore.open(campus) as store:
        result = ground(store, "Who has the address harvard1@example.com at Harvard?")
    assert not any("example" in m.value for m in result.matches)
    assert "example.com" not in describe(result)


def test_tables_are_ranked_by_the_values_they_hold_and_joined(campus: Path) -> None:
    """The table holding both of the question's values comes first; the joins listed are among the tables suggested."""
    with GraphStore.open(campus) as store:
        result = ground(store, "How many subjects did the Harvard Cross Enrollment Program offer in Summer Term 2012?")
    assert result.table_names[0] == "subjects" and "rooms" not in result.table_names
    assert {"departments", "staff"} <= set(result.table_names)
    joined = {(j["from_table"], j["from_column"], j["to_table"], j["to_column"]) for j in result.joins}
    assert ("subjects", "dept_code", "departments", "dept_code") in joined
    assert all(j["from_table"] in result.table_names and j["to_table"] in result.table_names for j in result.joins)
    text = describe(result)
    assert "subjects.offer_dept_name = 'Harvard Cross-Enrollment Prog' (30 rows)" in text
    assert "found by its words" in text and "subjects.dept_code = departments.dept_code" in text


def test_words_that_lead_nowhere_are_listed(campus: Path) -> None:
    """A question about nothing in the data: no value, no table, and its words reported as not found."""
    with GraphStore.open(campus) as store:
        result = ground(store, "Which volcano erupted loudest?")
    assert result.matches == [] and result.tables == []
    assert result.not_found == ["volcano", "erupted", "loudest"]
    assert describe(result).startswith("No stored value was found")


def test_tables_can_be_chosen_from_names_alone(campus: Path) -> None:
    """Without values: tables whose names share a word with the question first; something is always returned."""
    with GraphStore.open(campus) as store:
        assert tables_by_name(store, "How many rooms are there?", limit=1) == ["rooms"]
        assert tables_by_name(store, "Which department has most staff?", limit=2) == ["departments", "staff"]
        assert len(tables_by_name(store, "Which volcano erupted?", limit=3)) == 3


def test_the_ground_command_prints_what_was_found(campus: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Values with their columns, then the tables suggested with the reason for each."""
    assert cli.main(["ground", "--store", str(campus), "Subjects in Physics"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "'Physics':" in out and "Tables suggested, best first:" in out and "holds 'Physics' in" in out
