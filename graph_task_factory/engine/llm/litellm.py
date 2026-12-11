"""Client for a LiteLLM proxy, or any gateway that speaks the OpenAI chat API.

An answer is asked for in up to three ways, in order, until one fits the schema:

1. `json_schema`: a response format the gateway enforces;
2. `tool`: a forced call of a function whose arguments are the schema;
3. `text`: an instruction to answer with JSON, validated here.

A way the gateway rejects, or whose answer does not fit, moves on to the next.
The way that worked is tried first next time.

What does not move on: a refused key, no credit, a rate limit, a server error,
a timeout. Those are the gateway failing, not the way of asking, and the call
fails with `LLMError`. No other provider is asked instead (MOD-3). The key is
never put in an error message.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr

from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm import structured
from graph_task_factory.engine.llm.base import MAX_REPLY_BYTES, T, Usage

WAYS = ("json_schema", "tool", "text")
# Statuses that mean "this gateway or model does not take that request shape".
_REJECTED = frozenset({400, 404, 422})
_TOOL = "answer"


class _Rejected(Exception):
    """The gateway refused this way of asking."""


class LiteLLMClient:
    provider = "litellm"

    def __init__(
        self,
        base_url: str,
        api_key: SecretStr | str,
        model: str,
        *,
        max_output_tokens: int = 4096,
        request_timeout_sec: float = 600.0,
        connect_timeout_sec: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not base_url:
            raise LLMError("LITELLM_BASE_URL is not set")
        if not model:
            raise LLMError("No LiteLLM model is named: set LITELLM_DEFAULT_MODEL or the role's model")
        self.model = model
        self._max_tokens = max_output_tokens
        key = api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {key}"} if key else {},
            timeout=httpx.Timeout(request_timeout_sec, connect=connect_timeout_sec),
            transport=transport,
        )
        self._ways = list(WAYS)
        self.usage = Usage()
        # The way of asking that produced the last answer.
        self.last_way: str | None = None

    def close(self) -> None:
        self._http.close()

    # -- one request
    def _body(self, way: str, system: str, prompt: str, schema: type[BaseModel]) -> dict[str, Any]:
        spec = structured.json_schema(schema)
        user = prompt if way != "text" else f"{prompt}\n\n{structured.instruction(schema)}"
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self._max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if way == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": spec, "strict": True},
            }
        elif way == "tool":
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": _TOOL, "description": "Give the answer.", "parameters": spec},
                }
            ]
            body["tool_choice"] = {"type": "function", "function": {"name": _TOOL}}
        return body

    def _ask(self, way: str, system: str, prompt: str, schema: type[BaseModel]) -> str:
        """The model's raw answer text for one way of asking."""
        try:
            response = self._http.post("/chat/completions", json=self._body(way, system, prompt, schema))
        except httpx.TimeoutException as e:
            raise LLMError(f"{self.model} did not answer in time") from e
        except httpx.HTTPError as e:
            # The exception's text can hold the address but never the key, which
            # travels in a header; its type is enough to act on.
            raise LLMError(f"The model gateway could not be reached ({type(e).__name__})") from e
        self.usage.requests += 1
        status = response.status_code
        if status in (401, 403):
            raise LLMError("The model gateway refused the key")
        if status == 402:
            raise LLMError("The model gateway reports no credit left")
        if status == 429:
            raise LLMError("The model gateway is limiting requests; try again later")
        if status in _REJECTED:
            raise _Rejected(f"HTTP {status}")
        if status >= 400:
            raise LLMError(f"The model gateway failed (HTTP {status})")
        if len(response.content) > MAX_REPLY_BYTES:
            raise LLMError(f"The model's reply is larger than {MAX_REPLY_BYTES:,} bytes")
        try:
            data = response.json()
            choice = data["choices"][0]
            message = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise LLMError("The model gateway's reply was not in the expected form") from e

        used = data.get("usage") or {}
        if isinstance(used.get("prompt_tokens"), int) and isinstance(used.get("completion_tokens"), int):
            self.usage.prompt_tokens += used["prompt_tokens"]
            self.usage.completion_tokens += used["completion_tokens"]
        else:
            self.usage.unreported += 1

        if choice.get("finish_reason") == "length":
            raise structured.NoFit("the answer was cut off at the output limit")
        if way == "tool":
            calls = message.get("tool_calls") or []
            if not calls:
                raise structured.NoFit("the model did not call the function")
            arguments = calls[0].get("function", {}).get("arguments", "")
            return arguments if isinstance(arguments, str) else json.dumps(arguments)
        return message.get("content") or ""

    # -- interface
    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        problems = []
        for way in list(self._ways):
            try:
                answer = structured.parse(self._ask(way, system, prompt, schema), schema)
            except _Rejected as e:
                problems.append(f"{way}: the gateway rejected it ({e})")
                continue
            except structured.NoFit as e:
                problems.append(f"{way}: {e}")
                continue
            self.last_way = way
            # What worked goes first next time.
            self._ways.remove(way)
            self._ways.insert(0, way)
            return answer
        raise LLMError(f"{self.model} gave no answer that fits {schema.__name__} ({'; '.join(problems)})")
