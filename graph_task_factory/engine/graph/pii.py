"""Recognising columns that hold personal data, by fixed rules.

Two ways (docs/DESIGN.md, "Personal data"), neither of which asks a model, so
nothing is sent anywhere to decide it (GRF-16):

- by name: a word of the column's name is one of the workspace's words;
- by values: most of a sample of the column's values has the shape of an email
  address, a phone number, or a card or identity number.

This lowers what is exposed; it is not a guarantee. Personal data with no fixed
shape, such as people's names and free-text notes, is not recognised by values.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from graph_task_factory.utils import personal_data as _defaults

# Words that mark a column by name, kept where the platform can read them too: a workspace can
# replace the list (APP-9), and what it has not replaced must be what is used here.
DEFAULT_NAME_WORDS = _defaults.DEFAULT_NAME_WORDS

# A sample smaller than this says too little to mark a column on.
MIN_SAMPLE = 5
# Share of the sample that must have a personal-data shape. A starting value,
# to be set by measurement (docs/SRS.md, open issue 5).
MIN_SHARE = 0.8

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
# A phone number is recognised only when it is written with separators or a
# leading +. A bare run of digits is far more often an identifier than a phone.
_PHONE = re.compile(r"^(\+\d{1,3}[ .-]?)?(\(\d{2,4}\)[ .-]?|\d{2,4}[ .-])\d{3,4}[ .-]\d{3,4}$|^\+\d{8,15}$")
# United States social security number, as usually written.
_SSN = re.compile(r"^\d{3}-\d{2}-\d{4}$")
_CARD = re.compile(r"^\d(?:[ -]?\d){12,18}$")


def _luhn(digits: str) -> bool:
    """The check every payment card number passes; a random number passes one time in ten."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def value_shape(value: str) -> str | None:
    """The kind of personal data a single value looks like, or None."""
    v = value.strip()
    if _EMAIL.match(v):
        return "email address"
    if _SSN.match(v):
        return "identity number"
    if _CARD.match(v) and _luhn(re.sub(r"\D", "", v)):
        return "card number"
    if _PHONE.match(v):
        return "phone number"
    return None


def marked_by_name(column: str, words: Iterable[str] = DEFAULT_NAME_WORDS) -> str | None:
    """The word that marks this column by its name, or None.

    The name is split into words at anything that is not a letter or digit and
    at a change from lower to upper case, so `EMAIL_ADDRESS`, `emailAddress`
    and `email-address` all hold the word `email`. A plural counts.
    """
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", column)
    tokens = {t for t in re.split(r"[^a-z0-9]+", spaced.lower()) if t}
    for word in words:
        w = word.lower().strip()
        if w and (w in tokens or w + "s" in tokens or w + "es" in tokens):
            return w
    return None


def marked_by_values(values: list[str]) -> str | None:
    """The shape most of the sample has, or None. Empty values are not counted."""
    present = [v for v in values if v and v.strip()]
    if len(present) < MIN_SAMPLE:
        return None
    counts: dict[str, int] = {}
    for v in present:
        shape = value_shape(v)
        if shape:
            counts[shape] = counts.get(shape, 0) + 1
    if not counts:
        return None
    shape, n = max(counts.items(), key=lambda item: item[1])
    return shape if n / len(present) >= MIN_SHARE else None
