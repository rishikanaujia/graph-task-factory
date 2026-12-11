"""The interface every agent reaches a model through.

Stages depend on `LLMClient`, never on a concrete client, so they can be tested
with a scripted model and run against either provider unchanged.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class Role(StrEnum):
    """The four agents (docs/DESIGN.md, section 7). Each is given its own
    provider and model by settings."""

    DESIGNER = "designer"
    AUTHOR = "author"
    SOLVER = "solver"
    DESCRIBER = "describer"


@runtime_checkable
class LLMClient(Protocol):
    """One model, reached one way.

    `provider` and `model` are recorded in a task's evidence for every call
    that decided something (MOD-8), so they must name what actually answered.
    """

    provider: str
    model: str

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        """The model's answer as an instance of `schema`.

        Raises `LLMError` when the model cannot be reached or its answer does
        not fit the schema. An answer is never repaired by guessing, and no
        other model is asked instead (MOD-3, MOD-4).
        """
        ...


# The largest reply read from a model, in bytes. An answer is a few thousand characters: one larger is
# refused before it is read as JSON, so that a gateway that sends without end is not held in memory.
MAX_REPLY_BYTES = 1_000_000


class Usage(BaseModel):
    """What a client's requests cost so far.

    Token counts are added only when the provider reports them. `unreported`
    counts the requests that came back without counts, so a total is never
    shown as complete when it is not.
    """

    requests: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    unreported: int = 0
