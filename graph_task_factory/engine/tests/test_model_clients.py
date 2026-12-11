"""Model settings and the two model clients, against a pretend gateway.

No test here reaches a real model: every client is given an `httpx.MockTransport`
that plays the gateway's part and records what it was sent.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from graph_task_factory.engine import cli
from graph_task_factory.engine.config import ModelSettings, Provider
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm import LLMClient, Role, structured
from graph_task_factory.engine.llm.litellm import LiteLLMClient
from graph_task_factory.engine.llm.ollama import OllamaClient
from graph_task_factory.engine.llm.roles import RoleCheck, check_roles, client_for, clients_for_roles

KEY = "sk-test-not-a-real-key"


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str
    sql: str


GOOD = {"question": "How many?", "sql": "SELECT 1"}


class Gateway:
    """Plays a gateway: answers each request with what `reply` returns, and keeps the requests."""

    def __init__(self, reply: Callable[[dict, int], httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict] = []
        self._reply = reply

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.bodies.append(json.loads(request.content))
        return self._reply(self.bodies[-1], len(self.bodies))

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def chat(
    content: str | None = None, tool_arguments: str | None = None, finish: str = "stop", usage: bool = True
) -> httpx.Response:
    message: dict = {"role": "assistant", "content": content}
    if tool_arguments is not None:
        message["tool_calls"] = [{"type": "function", "function": {"name": "answer", "arguments": tool_arguments}}]
    body: dict = {"choices": [{"message": message, "finish_reason": finish}]}
    if usage:
        body["usage"] = {"prompt_tokens": 100, "completion_tokens": 20}
    return httpx.Response(200, json=body)


def litellm(gateway: Gateway) -> LiteLLMClient:
    return LiteLLMClient("https://gateway.example/v1/", KEY, "big-model", transport=gateway.transport)


def ollama(gateway: Gateway, **options: object) -> OllamaClient:
    return OllamaClient("http://localhost:11434", "qwen3:8b", transport=gateway.transport, **options)  # type: ignore[arg-type]


def said(content: str, **more: object) -> httpx.Response:
    return httpx.Response(
        200, json={"message": {"content": content}, "prompt_eval_count": 30, "eval_count": 10, **more}
    )


# ---------------------------------------------------------------- settings


def test_defaults_when_nothing_is_set() -> None:
    """With an empty environment: LiteLLM by default, the local model named, thinking off."""
    settings = ModelSettings.from_env({})
    assert settings.default_provider is Provider.LITELLM
    assert (settings.local_llm_model, settings.ollama_think, settings.ollama_num_ctx) == (
        "qwen3:8b",
        False,
        12288,
    )
    assert settings.for_role(Role.AUTHOR).provider is Provider.LITELLM


def test_each_role_can_name_its_own_provider_and_model() -> None:
    """A role's setting wins; an unset role uses the default provider and its default model."""
    settings = ModelSettings.from_env(
        {
            "DEFAULT_PROVIDER": "litellm",
            "LITELLM_DEFAULT_MODEL": "big-model",
            "LOCAL_LLM_MODEL": "small-model",
            "SOLVER_PROVIDER": "ollama",
            "AUTHOR_MODEL": "author-model",
            "DESCRIBER_PROVIDER": "OLLAMA",
            "DESCRIBER_MODEL": "tiny",
            "DESIGNER_MODEL": "  ",
        }
    )
    assert settings.for_role(Role.DESIGNER).model_dump() == {"provider": "litellm", "model": "big-model"}
    assert settings.for_role(Role.AUTHOR).model_dump() == {"provider": "litellm", "model": "author-model"}
    assert settings.for_role(Role.SOLVER).model_dump() == {"provider": "ollama", "model": "small-model"}
    assert settings.for_role(Role.DESCRIBER).model_dump() == {"provider": "ollama", "model": "tiny"}


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"DEFAULT_PROVIDER": "openai"}, "DEFAULT_PROVIDER must be litellm or ollama"),
        ({"SOLVER_PROVIDER": "local"}, "SOLVER_PROVIDER must be litellm or ollama"),
        ({"OLLAMA_NUM_CTX": "lots"}, "OLLAMA_NUM_CTX must be a number"),
        ({"OLLAMA_THINK": "maybe"}, "OLLAMA_THINK must be true or false"),
    ],
)
def test_a_setting_that_cannot_be_used_is_reported_by_name(env: dict, message: str) -> None:
    """A typing mistake is an error naming the variable, not a silent fall back to the default."""
    with pytest.raises(LLMError, match=message):
        ModelSettings.from_env(env)


def test_the_key_is_not_shown_when_settings_are_printed() -> None:
    """Printing or logging model settings never reveals the key."""
    settings = ModelSettings.from_env({"LITELLM_API_KEY": KEY})
    assert KEY not in repr(settings) and KEY not in settings.model_dump_json()


# ---------------------------------------------------------------- finding the answer in a reply


@pytest.mark.parametrize(
    "reply",
    [
        '{"question": "How many?", "sql": "SELECT 1"}',
        '```json\n{"question": "How many?", "sql": "SELECT 1"}\n```',
        '<think>Let me think {about} this.</think>\n{"question": "How many?", "sql": "SELECT 1"}',
        'Here you go: {"question": "How many?", "sql": "SELECT 1"} Hope that helps.',
    ],
)
def test_an_answer_is_found_inside_a_fence_thinking_or_prose(reply: str) -> None:
    """A code fence, a thinking block and surrounding words are set aside; the object is then validated."""
    assert structured.parse(reply, Answer).model_dump() == GOOD


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "I cannot answer that.",
        '{"question": "only half"',
        '{"question": "x"}',
        '{"question": "x", "sql": "y", "extra": 1}',
    ],
)
def test_a_reply_that_does_not_fit_is_refused_not_mended(reply: str) -> None:
    """No object, a cut-off object, a missing field or an unknown field: each is refused."""
    with pytest.raises(structured.NoFit):
        structured.parse(reply, Answer)


# ---------------------------------------------------------------- LiteLLM


def test_the_first_way_is_a_schema_the_gateway_enforces() -> None:
    """One request: the JSON schema as a strict response format, the key in a header, the limits set."""
    gateway = Gateway(lambda body, n: chat(json.dumps(GOOD)))
    client = litellm(gateway)
    assert client.generate(system="sys", prompt="ask", schema=Answer).model_dump() == GOOD
    (body,) = gateway.bodies
    assert body["model"] == "big-model" and body["max_tokens"] == 4096
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert gateway.requests[0].headers["authorization"] == f"Bearer {KEY}"
    assert str(gateway.requests[0].url) == "https://gateway.example/v1/chat/completions"
    assert client.last_way == "json_schema" and isinstance(client, LLMClient)


def test_a_way_the_gateway_rejects_moves_on_to_the_next_and_is_remembered() -> None:
    """The schema format is refused (400): a forced function call works, and goes first next time."""

    def reply(body: dict, n: int) -> httpx.Response:
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format not supported"})
        return chat(tool_arguments=json.dumps(GOOD))

    gateway = Gateway(reply)
    client = litellm(gateway)
    assert client.generate(system="s", prompt="p", schema=Answer).model_dump() == GOOD
    assert client.last_way == "tool"
    assert gateway.bodies[1]["tool_choice"]["function"]["name"] == "answer"
    client.generate(system="s", prompt="p", schema=Answer)
    assert len(gateway.bodies) == 3 and "tools" in gateway.bodies[2]


def test_an_answer_that_does_not_fit_moves_on_to_the_next_way() -> None:
    """A schema answer missing a field, then no function call, then plain JSON that fits."""
    replies = [chat('{"question": "x"}'), chat("no call made"), chat(f"```json\n{json.dumps(GOOD)}\n```")]
    gateway = Gateway(lambda body, n: replies[n - 1])
    client = litellm(gateway)
    assert client.generate(system="s", prompt="p", schema=Answer).model_dump() == GOOD
    assert client.last_way == "text"
    assert "It must match this JSON schema" in gateway.bodies[2]["messages"][1]["content"]
    assert "response_format" not in gateway.bodies[2] and "tools" not in gateway.bodies[2]


def test_when_no_way_gives_a_fitting_answer_the_call_fails_and_says_why() -> None:
    """Three ways, three misfits: an LLMError that names each. Nothing is guessed."""
    gateway = Gateway(lambda body, n: chat("I would rather not."))
    with pytest.raises(LLMError, match=r"gave no answer that fits Answer .*json_schema: .*tool: .*text: "):
        litellm(gateway).generate(system="s", prompt="p", schema=Answer)
    assert len(gateway.bodies) == 3


def test_an_answer_cut_off_at_the_limit_does_not_count() -> None:
    """A reply that stopped at the output limit is not an answer, even if it parses."""
    gateway = Gateway(lambda body, n: chat(json.dumps(GOOD), finish="length"))
    with pytest.raises(LLMError, match="cut off at the output limit"):
        litellm(gateway).generate(system="s", prompt="p", schema=Answer)


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "refused the key"),
        (403, "refused the key"),
        (402, "no credit left"),
        (429, "limiting requests"),
        (500, r"failed \(HTTP 500\)"),
        (503, r"failed \(HTTP 503\)"),
    ],
)
def test_a_failing_gateway_fails_the_call_at_once(status: int, message: str) -> None:
    """A refused key, no credit, a rate limit or a server error is not a reason to try another way."""
    gateway = Gateway(lambda body, n: httpx.Response(status, json={"error": f"detail mentioning {KEY}"}))
    with pytest.raises(LLMError, match=message) as raised:
        litellm(gateway).generate(system="s", prompt="p", schema=Answer)
    assert len(gateway.bodies) == 1
    assert KEY not in str(raised.value)


def test_a_gateway_that_cannot_be_reached_or_times_out_fails_without_the_key() -> None:
    """A connection error and a timeout are LLMErrors that never repeat the key."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot connect with {KEY}")

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow")

    for handler, message in ((refuse, "could not be reached"), (slow, "did not answer in time")):
        client = LiteLLMClient("https://gateway.example", KEY, "m", transport=httpx.MockTransport(handler))
        with pytest.raises(LLMError, match=message) as raised:
            client.generate(system="s", prompt="p", schema=Answer)
        assert KEY not in str(raised.value)


def test_tokens_are_added_up_and_missing_counts_are_counted_as_missing() -> None:
    """Reported tokens are totalled; a reply without counts is recorded as unreported, not as zero."""
    replies = [chat(json.dumps(GOOD)), chat(json.dumps(GOOD), usage=False)]
    gateway = Gateway(lambda body, n: replies[n - 1])
    client = litellm(gateway)
    client.generate(system="s", prompt="p", schema=Answer)
    client.generate(system="s", prompt="p", schema=Answer)
    assert client.usage.model_dump() == {
        "requests": 2,
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "unreported": 1,
    }


def test_a_client_needs_an_address_and_a_model() -> None:
    """Without a gateway address or a model name the client cannot be made."""
    with pytest.raises(LLMError, match="LITELLM_BASE_URL is not set"):
        LiteLLMClient("", KEY, "m")
    with pytest.raises(LLMError, match="No LiteLLM model is named"):
        LiteLLMClient("https://gateway.example", KEY, "")


# ---------------------------------------------------------------- Ollama


def test_every_request_sets_the_context_the_output_limit_and_thinking_off() -> None:
    """The schema goes in `format`; the context window, output limit and thinking switch are always sent."""
    gateway = Gateway(lambda body, n: said(json.dumps(GOOD)))
    client = ollama(gateway, num_ctx=8192, num_predict=512)
    assert client.generate(system="sys", prompt="ask", schema=Answer).model_dump() == GOOD
    (body,) = gateway.bodies
    assert body["options"] == {"num_ctx": 8192, "num_predict": 512}
    assert body["think"] is False and body["stream"] is False
    assert body["format"]["properties"].keys() == {"question", "sql"}
    assert str(gateway.requests[0].url) == "http://localhost:11434/api/chat"
    assert "authorization" not in gateway.requests[0].headers
    assert client.last_way == "schema" and client.usage.prompt_tokens == 30


def test_thinking_can_be_left_on() -> None:
    """When configured, the switch is sent as true."""
    gateway = Gateway(lambda body, n: said(json.dumps(GOOD)))
    ollama(gateway, think=True).generate(system="s", prompt="p", schema=Answer)
    assert gateway.bodies[0]["think"] is True


def test_a_model_with_no_thinking_is_asked_again_without_the_switch() -> None:
    """Ollama refuses the switch for a model that cannot think: it is dropped, for this and later requests."""

    def reply(body: dict, n: int) -> httpx.Response:
        if "think" in body:
            return httpx.Response(400, json={"error": '"plain-model" does not support thinking'})
        return said(json.dumps(GOOD))

    gateway = Gateway(reply)
    client = ollama(gateway)
    client.generate(system="s", prompt="p", schema=Answer)
    client.generate(system="s", prompt="p", schema=Answer)
    assert ["think" in b for b in gateway.bodies] == [True, False, False]


def test_a_misfit_falls_back_to_json_mode_then_plain_text() -> None:
    """A schema answer that does not fit, then JSON mode that does not, then plain text that does."""
    replies = [said('{"question": 1}'), said("{}"), said(f"<think>hm</think>{json.dumps(GOOD)}")]
    gateway = Gateway(lambda body, n: replies[n - 1])
    client = ollama(gateway)
    assert client.generate(system="s", prompt="p", schema=Answer).model_dump() == GOOD
    assert client.last_way == "text"
    assert gateway.bodies[1]["format"] == "json" and "format" not in gateway.bodies[2]
    assert "It must match this JSON schema" in gateway.bodies[1]["messages"][1]["content"]


def test_an_answer_cut_off_by_the_output_limit_is_refused() -> None:
    """A small model that ran to the limit has not answered."""
    gateway = Gateway(lambda body, n: said(json.dumps(GOOD), done_reason="length"))
    with pytest.raises(LLMError, match="cut off at the output limit"):
        ollama(gateway).generate(system="s", prompt="p", schema=Answer)


def test_a_missing_model_or_unreachable_ollama_fails_the_call() -> None:
    """A model that is not installed, and a server that is not running, are LLMErrors that say so."""
    gateway = Gateway(lambda body, n: httpx.Response(404, json={"error": "model 'qwen3:8b' not found"}))
    with pytest.raises(LLMError, match="Ollama has no model named qwen3:8b"):
        ollama(gateway).generate(system="s", prompt="p", schema=Answer)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = OllamaClient("http://localhost:11434", "m", transport=httpx.MockTransport(refuse))
    with pytest.raises(LLMError, match="Ollama could not be reached"):
        client.generate(system="s", prompt="p", schema=Answer)


# ---------------------------------------------------------------- roles


def test_roles_get_the_client_their_settings_name_and_share_one_per_model() -> None:
    """Two roles on the same provider and model share a client; a role on another provider has its own."""
    settings = ModelSettings.from_env(
        {
            "LITELLM_BASE_URL": "https://gateway.example",
            "LITELLM_DEFAULT_MODEL": "big",
            "SOLVER_PROVIDER": "ollama",
        }
    )
    clients = clients_for_roles(settings)
    assert clients[Role.DESIGNER] is clients[Role.AUTHOR] is clients[Role.DESCRIBER]
    assert (clients[Role.AUTHOR].provider, clients[Role.AUTHOR].model) == ("litellm", "big")
    assert (clients[Role.SOLVER].provider, clients[Role.SOLVER].model) == ("ollama", "qwen3:8b")


def test_a_role_whose_provider_is_not_configured_fails_and_is_not_given_the_other() -> None:
    """LiteLLM named but no address set: an error, never the local model instead."""
    settings = ModelSettings.from_env({"DEFAULT_PROVIDER": "litellm"})
    with pytest.raises(LLMError, match="LITELLM_BASE_URL is not set"):
        client_for(settings.for_role(Role.AUTHOR), settings)
    checks = check_roles(settings)
    assert [c.ok for c in checks] == [False] * 4
    assert all(c.provider == "litellm" and "LITELLM_BASE_URL is not set" in c.detail for c in checks)


# ---------------------------------------------------------------- the models command


def test_the_models_command_reports_each_role_and_fails_if_any_does(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One line per role saying where its prompts go; exit 1 when a role cannot answer."""
    monkeypatch.chdir(tmp_path)
    results = [
        RoleCheck(Role.DESIGNER, "ollama", "qwen3:8b", True, "answered by schema", 1.2),
        RoleCheck(Role.AUTHOR, "litellm", "big", False, "The model gateway refused the key", 0.4),
    ]
    monkeypatch.setattr(cli, "check_roles", lambda settings: results)
    assert cli.main(["models"]) == cli.EXIT_FAILED
    out = capsys.readouterr().out
    assert "designer   ok      ollama   qwen3:8b  stays on this machine; answered by schema; 1.2 s" in out
    assert "author     FAILED  litellm  big       sent to the gateway; The model gateway refused the key" in out
    monkeypatch.setattr(cli, "check_roles", lambda settings: results[:1])
    assert cli.main(["models"]) == cli.EXIT_OK


def test_the_models_command_reads_dotenv_only_from_the_current_folder_and_the_shell_wins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Settings come from `.env` in the current folder; a variable already set is not replaced."""
    (tmp_path / ".env").write_text("LOCAL_LLM_MODEL=from-file\nDEFAULT_PROVIDER=ollama\nOLLAMA_NUM_CTX=2048\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OLLAMA_NUM_CTX", "4096")
    for name in ("LOCAL_LLM_MODEL", "DEFAULT_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    seen: list[ModelSettings] = []
    monkeypatch.setattr(cli, "check_roles", lambda settings: seen.append(settings) or [])
    cli.main(["models"])
    assert (seen[0].local_llm_model, seen[0].default_provider, seen[0].ollama_num_ctx) == (
        "from-file",
        Provider.OLLAMA,
        4096,
    )
    # load_dotenv put the file's values into this process; take them out again.
    for name in ("LOCAL_LLM_MODEL", "DEFAULT_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


def test_a_bad_setting_makes_the_models_command_fail_with_its_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A setting that cannot be used is reported on stderr with exit 1, before any model is asked."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEFAULT_PROVIDER", "openai")
    assert cli.main(["models"]) == cli.EXIT_FAILED
    assert "error: DEFAULT_PROVIDER must be litellm or ollama" in capsys.readouterr().err
