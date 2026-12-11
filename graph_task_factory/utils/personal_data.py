"""The defaults for recognising personal data, where the engine and the platform can both read them.

The engine marks a column as personal data by a word in its name or by the
shape of its values (`engine/graph/pii.py`). A workspace's owner may change
how; the platform keeps what they chose and hands it to each build. What a
workspace has not chosen is what is here, so that the application shows the
same defaults the engine uses and the two cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass

# Words that mark a column by name. A workspace can replace the list (APP-9).
DEFAULT_NAME_WORDS: tuple[str, ...] = (
    "email", "phone", "mobile", "ssn", "password", "passwd", "token", "secret",
    "address", "birth", "dob", "salary", "passport",
)  # fmt: skip


@dataclass(frozen=True)
class PersonalDataSettings:
    """How a workspace has personal data recognised and handled. The defaults are the cautious ones the engine has."""

    # Whether columns are marked at all. Off, builds skip the step; columns a person marked stay marked.
    detect: bool = True
    # Words in a column's name that mark it.
    name_words: tuple[str, ...] = DEFAULT_NAME_WORDS
    # Whether a sample of a text column's values is also tested for the shape of personal data.
    by_values: bool = True
    # Whether a marked column's name, as well as its values, is kept from the model. Used when tasks are generated.
    hide_names: bool = False
    # Whether a marked column may be a join key. A join compares values inside the database and reads none out.
    join_keys: bool = True

    def as_data(self) -> dict[str, object]:
        return {
            "detect": self.detect,
            "name_words": list(self.name_words),
            "by_values": self.by_values,
            "hide_names": self.hide_names,
            "join_keys": self.join_keys,
        }
