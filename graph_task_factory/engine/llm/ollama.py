"""Client for a local model served by Ollama.

Every request sets the context window and an output limit, and turns the
model's "thinking" off unless configured otherwise (MOD-5). Ollama's own
default context is smaller than a long prompt and cuts it without an error;
without an output limit a small model that starts repeating itself writes until
the request times out; and thinking output slows replies and breaks structured
answers on small models.

An answer is asked for in up to three ways, in order, until one fits:

1. `schema`: Ollama's `format` set to the JSON schema, which constrains the output;
2. `json`: `format` set to "json", with the schema given in the prompt;
3. `text`: no format, the schema in the prompt, validated here.

Nothing leaves the machine Ollama runs on. If it cannot be reached or the model
is not installed, the call fails with `LLMError`; no other provider is asked.
"""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import BaseModel

from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm import structured
from graph_task_factory.engine.llm.base import MAX_REPLY_BYTES, T, Usage

WAYS = ("schema", "json", "text")


class _Rejected(Exception):
    """Ollama refused this way of asking."""


class OllamaClient:
    provider = "ollama"

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        num_ctx: int = 12288,
        num_predict: int = 4096,
        think: bool = False,
        request_timeout_sec: float = 600.0,
        connect_timeout_sec: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not model:
            raise LLMError("No local model is named: set LOCAL_LLM_MODEL or the role's model")
        self.model = model
        self._options = {"num_ctx": num_ctx, "num_predict": num_predict}
        self._think = think
        # Set when a model says it has no thinking to switch: the switch is then left out.
        self._send_think = True
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(request_timeout_sec, connect=connect_timeout_sec),
            transport=transport,
        )
        self._ways = list(WAYS)
        self.usage = Usage()
        self.last_way: str | None = None

    def close(self) -> None:
        self._http.close()

    def _body(self, way: str, system: str, prompt: str, schema: type[BaseModel]) -> dict[str, Any]:
        user = prompt if way == "schema" else f"{prompt}\n\n{structured.instruction(schema)}"
        body: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "options": self._options,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if self._send_think:
            body["think"] = self._think
        if way == "schema":
            body["format"] = structured.json_schema(schema)
        elif way == "json":
            body["format"] = "json"
        return body

    def _ask(self, way: str, system: str, prompt: str, schema: type[BaseModel]) -> str:
        try:
            response = self._http.post("/api/chat", json=self._body(way, system, prompt, schema))
        except httpx.TimeoutException as e:
            raise LLMError(f"{self.model} did not answer in time") from e
        except httpx.HTTPError as e:
            raise LLMError(f"Ollama could not be reached ({type(e).__name__})") from e
        self.usage.requests += 1
        if len(response.content) > MAX_REPLY_BYTES:
            raise LLMError(f"The model's reply is larger than {MAX_REPLY_BYTES:,} bytes")
        try:
            data = response.json()
        except ValueError as e:
            raise LLMError("Ollama's reply was not in the expected form") from e
        if response.status_code >= 400:
            error = str(data.get("error", "")) if isinstance(data, dict) else ""
            if "think" in error.lower() and self._send_think:
                # The model has no thinking to switch off. Ask again without the switch.
                self._send_think = False
                return self._ask(way, system, prompt, schema)
            if response.status_code == 404 or "not found" in error.lower():
                raise LLMError(f"Ollama has no model named {self.model}")
            if response.status_code == 400:
                raise _Rejected(error[:200] or "HTTP 400")
            raise LLMError(f"Ollama failed (HTTP {response.status_code})")

        if isinstance(data.get("prompt_eval_count"), int) and isinstance(data.get("eval_count"), int):
            self.usage.prompt_tokens += data["prompt_eval_count"]
            self.usage.completion_tokens += data["eval_count"]
        else:
            self.usage.unreported += 1
        if data.get("done_reason") == "length":
            raise structured.NoFit("the answer was cut off at the output limit")
        return (data.get("message") or {}).get("content") or ""

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        problems = []
        for way in list(self._ways):
            try:
                answer = structured.parse(self._ask(way, system, prompt, schema), schema)
            except _Rejected as e:
                problems.append(f"{way}: Ollama rejected it ({e})")
                continue
            except structured.NoFit as e:
                problems.append(f"{way}: {e}")
                continue
            self.last_way = way
            self._ways.remove(way)
            self._ways.insert(0, way)
            return answer
        raise LLMError(f"{self.model} gave no answer that fits {schema.__name__} ({'; '.join(problems)})")
