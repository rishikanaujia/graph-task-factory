"""Recognising personal data by fixed rules: a column's name, and the shape of its values."""

from __future__ import annotations

import pytest

from graph_task_factory.engine.graph import pii


@pytest.mark.parametrize(
    ("value", "shape"),
    [
        ("ada@example.com", "email address"),
        ("  ada@example.co.uk ", "email address"),
        ("123-45-6789", "identity number"),
        ("4111 1111 1111 1111", "card number"),
        ("4111-1111-1111-1111", "card number"),
        ("+1 617-253-1000", "phone number"),
        ("(617) 253-1000", "phone number"),
        ("617-253-1000", "phone number"),
        ("+4915112345678", "phone number"),
    ],
)
def test_values_with_a_personal_shape_are_recognised(value: str, shape: str) -> None:
    """Emails, identity numbers, card numbers and phone numbers as they are usually written."""
    assert pii.value_shape(value) == shape


@pytest.mark.parametrize(
    "value",
    [
        "934436554",
        "6172531000",
        "4111 1111 1111 1112",
        "Mathematics",
        "2012SU",
        "32",
        "a@b",
        "",
        "2024-03-20",
    ],
)
def test_values_that_only_resemble_personal_data_are_not(value: str) -> None:
    """A bare run of digits is an identifier, not a phone; a card number must pass its check digit."""
    assert pii.value_shape(value) is None


@pytest.mark.parametrize(
    ("column", "word"),
    [
        ("EMAIL_ADDRESS", "email"),
        ("emailAddress", "email"),
        ("OFFICE_PHONE", "phone"),
        ("phones", "phone"),
        ("ADDRESSES", "address"),
        ("date_of_birth", "birth"),
        ("Salary", "salary"),
    ],
)
def test_a_column_is_marked_by_a_word_of_its_name(column: str, word: str) -> None:
    """The name is split at underscores, other punctuation and camel case; a plural counts."""
    assert pii.marked_by_name(column) == word


@pytest.mark.parametrize("column", ["FEMALE", "KRB_NAME", "TOKENIZED", "department", "phoneme", "birthday_cake"])
def test_a_word_inside_another_word_does_not_mark_a_column(column: str) -> None:
    """`FEMALE` holds 'email' as letters but not as a word."""
    assert pii.marked_by_name(column) is None


def test_the_words_can_be_replaced() -> None:
    """A workspace's own list is used instead of the default."""
    assert pii.marked_by_name("patient_mrn", words=("mrn",)) == "mrn"
    assert pii.marked_by_name("email", words=("mrn",)) is None


def test_a_column_is_marked_when_most_of_its_sample_has_one_shape() -> None:
    """Eight emails in ten values marks the column; seven does not."""
    emails = [f"p{i}@example.com" for i in range(8)]
    assert pii.marked_by_values(emails + ["n/a", "unknown"]) == "email address"
    assert pii.marked_by_values(emails[:7] + ["n/a", "unknown", "none"]) is None


def test_a_sample_too_small_marks_nothing() -> None:
    """Four values say too little, even if every one is an email. Empty values are not counted."""
    assert pii.marked_by_values(["a@b.co", "c@d.co", "e@f.co", "g@h.co"]) is None
    assert pii.marked_by_values(["a@b.co", "c@d.co", "e@f.co", "g@h.co", "", "  ", ""]) is None
    assert pii.marked_by_values([]) is None


def test_ordinary_values_mark_nothing() -> None:
    """Names of departments are not personal data by shape."""
    assert pii.marked_by_values(["Mathematics", "Physics", "Chemistry", "Biology", "History", "Music"]) is None
