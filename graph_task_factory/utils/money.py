"""The label that amounts of money carry (docs/product/R6.md). One for the installation; nothing is converted."""

from __future__ import annotations

CURRENCY_ENV = "GTF_CURRENCY"
DEFAULT_CURRENCY = "USD"


def currency_label(text: str) -> str:
    """The label for amounts: a few letters, such as USD or EUR. Raises `ValueError` otherwise, so that a
    mistyped one is seen when the service starts."""
    label = text.strip().upper() or DEFAULT_CURRENCY
    if not (2 <= len(label) <= 8 and label.isalpha() and label.isascii()):
        raise ValueError(f"{CURRENCY_ENV} must be a few letters, such as USD or EUR")
    return label
