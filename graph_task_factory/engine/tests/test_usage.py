"""What model clients used since they were last asked: by provider and model, each client once."""

from __future__ import annotations

from graph_task_factory.engine.llm import ScriptedLLM
from graph_task_factory.engine.llm.base import Usage
from graph_task_factory.engine.llm.usage import Meter, Used


class Counting:
    """A stand-in for a client that counts as the real ones do."""

    def __init__(self, provider: str, model: str) -> None:
        self.provider, self.model, self.usage = provider, model, Usage()

    def ask(self, sent: int, received: int, reported: bool = True) -> None:
        self.usage.requests += 1
        if reported:
            self.usage.prompt_tokens += sent
            self.usage.completion_tokens += received
        else:
            self.usage.unreported += 1


def test_a_meter_gives_what_each_model_was_asked_since_it_was_last_read() -> None:
    """Two reads: each has only what happened since the one before, and a model asked nothing is left out."""
    small, big = Counting("ollama", "small"), Counting("litellm", "big")
    meter = Meter([small, big])
    small.ask(100, 20)
    small.ask(50, 5)
    big.ask(1000, 300)
    assert meter.take() == [Used("ollama", "small", 2, 150, 25, 0), Used("litellm", "big", 1, 1000, 300, 0)]
    assert meter.take() == []
    big.ask(10, 1)
    assert meter.take() == [Used("litellm", "big", 1, 10, 1, 0)]


def test_what_was_used_before_the_meter_was_made_is_not_counted() -> None:
    """A client that has been at work already: only what it does from here on is this work's."""
    client = Counting("ollama", "small")
    client.ask(900, 90)
    meter = Meter([client])
    client.ask(100, 10)
    assert meter.take() == [Used("ollama", "small", 1, 100, 10, 0)]


def test_a_client_shared_by_several_roles_is_counted_once_and_two_of_one_model_are_added() -> None:
    """The author and the solver on one client: its requests once. Two clients of the same model: one line."""
    shared, other = Counting("ollama", "small"), Counting("ollama", "small")
    meter = Meter([shared, shared, None, other])
    shared.ask(100, 10)
    other.ask(40, 4)
    assert meter.take() == [Used("ollama", "small", 2, 140, 14, 0)]


def test_a_request_with_no_token_count_is_counted_as_such_and_adds_no_tokens() -> None:
    """The provider reported nothing for one request: it is a request, and its tokens are in no total."""
    client = Counting("litellm", "big")
    meter = Meter([client])
    client.ask(100, 10)
    client.ask(0, 0, reported=False)
    assert meter.take() == [Used("litellm", "big", 2, 100, 10, 1)]


def test_a_stand_in_that_counts_nothing_has_used_nothing_that_can_be_counted() -> None:
    """A scripted model in a test has no counts: it gives no line and breaks nothing."""
    assert Meter([ScriptedLLM([])]).take() == []
