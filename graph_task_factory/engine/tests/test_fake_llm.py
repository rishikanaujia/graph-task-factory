"""The scripted model returns what it was given, in order, and fails loudly otherwise."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ConfigDict

from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm import LLMClient, ScriptedLLM


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class Other(BaseModel):
    number: int


def test_answers_come_back_in_order_and_calls_are_recorded() -> None:
    """Two answers are returned one per call, and each call is kept for the test to read."""
    llm = ScriptedLLM([Answer(text="one"), {"text": "two"}])
    first = llm.generate(system="s", prompt="first?", schema=Answer)
    second = llm.generate(system="s", prompt="second?", schema=Answer)
    assert (first.text, second.text) == ("one", "two")
    assert [c.prompt for c in llm.calls] == ["first?", "second?"]
    assert llm.remaining == 0


def test_it_satisfies_the_model_interface() -> None:
    """Code that takes an LLMClient accepts the scripted model."""
    assert isinstance(ScriptedLLM([]), LLMClient)


def test_asking_for_more_answers_than_were_scripted_fails() -> None:
    """An unexpected extra question breaks the test instead of getting an answer."""
    llm = ScriptedLLM([Answer(text="only")])
    llm.generate(system="", prompt="", schema=Answer)
    with pytest.raises(LLMError, match="asked for answer 2"):
        llm.generate(system="", prompt="", schema=Answer)


def test_an_answer_that_does_not_fit_the_schema_is_refused() -> None:
    """A dict with an unknown field, or an answer of another type, is an LLMError."""
    with pytest.raises(LLMError, match="does not fit"):
        ScriptedLLM([{"text": "x", "extra": 1}]).generate(system="", prompt="", schema=Answer)
    with pytest.raises(LLMError, match="was asked for"):
        ScriptedLLM([Other(number=1)]).generate(system="", prompt="", schema=Answer)


def test_a_scripted_failure_is_raised() -> None:
    """A model that cannot be reached is scripted by giving the error to raise."""
    llm = ScriptedLLM([LLMError("the model did not answer")])
    with pytest.raises(LLMError, match="did not answer"):
        llm.generate(system="", prompt="", schema=Answer)
