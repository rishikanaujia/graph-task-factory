"""What each provider offers: listed when it answers, and said plainly when it does not."""

from __future__ import annotations

import httpx
import pytest

from graph_task_factory.engine.config import ModelSettings, Provider
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm.base import Role
from graph_task_factory.engine.llm.offered import Offered, offered

GATEWAY = "https://gateway.example/v1"
KEY = "a-model-key-that-must-not-leak"
SETTINGS = ModelSettings(litellm_base_url=GATEWAY, litellm_api_key=KEY, ollama_base_url="http://local.example:11434")


def answering(gateway: httpx.Response | Exception, local: httpx.Response | Exception) -> httpx.MockTransport:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answer = gateway if request.url.host == "gateway.example" else local
        if isinstance(answer, Exception):
            raise answer
        return answer

    transport = httpx.MockTransport(handle)
    transport.seen = seen  # type: ignore[attr-defined]
    return transport


def test_each_provider_is_asked_for_its_models_in_its_own_way_and_the_names_are_listed_in_order() -> None:
    """The gateway is asked as any OpenAI-compatible service is, with the key; the local server for what it
    has pulled, with none. Names come back sorted, each once."""
    transport = answering(
        httpx.Response(200, json={"data": [{"id": "large"}, {"id": "claude"}, {"id": "large"}, {"object": "x"}]}),
        httpx.Response(200, json={"models": [{"name": "qwen3:8b"}, {"name": "bge-m3:latest"}]}),
    )
    gateway, local = offered(SETTINGS, transport)
    assert gateway == Offered(Provider.LITELLM, ("claude", "large"))
    assert local == Offered(Provider.OLLAMA, ("bge-m3:latest", "qwen3:8b"))
    to_gateway, to_local = transport.seen  # type: ignore[attr-defined]
    assert (str(to_gateway.url), to_gateway.headers["authorization"]) == (f"{GATEWAY}/models", f"Bearer {KEY}")
    assert str(to_local.url) == "http://local.example:11434/api/tags" and "authorization" not in to_local.headers


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (httpx.Response(401, json={"error": "bad key"}), "refused this installation's key"),
        (httpx.Response(500, text="broken"), "answered 500 when asked for its models"),
        (httpx.Response(200, text="<html>"), "was not in the expected form"),
        (httpx.Response(200, json={"data": []}), "listed no models"),
        (httpx.ConnectError("no route to gateway.example"), "could not be reached (ConnectError)"),
        (httpx.ReadTimeout("slow"), "did not answer in time"),
    ],
)
def test_a_provider_that_cannot_be_listed_says_why_without_its_address_or_key(
    answer: httpx.Response | Exception, says: str
) -> None:
    """Nothing is raised: the gateway's failure is its answer, and the local server is still listed."""
    gateway, local = offered(SETTINGS, answering(answer, httpx.Response(200, json={"models": [{"name": "small"}]})))
    assert gateway.models == () and says in gateway.problem
    assert "gateway.example" not in gateway.problem and KEY not in gateway.problem
    assert local == Offered(Provider.OLLAMA, ("small",))


def test_an_installation_with_no_gateway_says_so_and_asks_nothing_of_one() -> None:
    transport = answering(httpx.Response(500), httpx.Response(200, json={"models": []}))
    gateway, local = offered(ModelSettings(ollama_base_url="http://local.example:11434"), transport)
    assert gateway == Offered(Provider.LITELLM, (), "No model gateway is set up on this installation.")
    assert local.problem == "The local model server has no model."
    assert [r.url.host for r in transport.seen] == ["local.example"]  # type: ignore[attr-defined]


def test_settings_can_be_given_other_models_for_some_roles_keeping_their_addresses_and_key() -> None:
    """Work that names its own models: the role asks for that model; where it is reached does not change."""
    named = SETTINGS.with_roles({"author": {"provider": "litellm", "model": "large"}})
    assert (named.for_role(Role.AUTHOR).provider, named.for_role(Role.AUTHOR).model) == (Provider.LITELLM, "large")
    assert named.for_role(Role.SOLVER) == SETTINGS.for_role(Role.SOLVER)
    assert (named.litellm_base_url, named.litellm_api_key) == (SETTINGS.litellm_base_url, SETTINGS.litellm_api_key)
    assert SETTINGS.roles == {}, "the settings they were made from are as they were"
    for wrong in (
        {"reviewer": {"provider": "ollama", "model": "x"}},
        {"author": {"provider": "nowhere", "model": "x"}},
    ):
        with pytest.raises(LLMError, match="cannot be used"):
            SETTINGS.with_roles(wrong)
    with pytest.raises(LLMError):
        SETTINGS.with_roles({"author": {"provider": "ollama"}})  # type: ignore[dict-item]
