"""Getting an answer that fits a schema out of a model, whichever way it will give one.

Gateways and local models differ in what they honour: some enforce a JSON
schema, some only a tool call, some neither. A client therefore tries its ways
in order and validates the result against the Pydantic model every time
(docs/TDD.md, section 5). An answer that does not fit is refused, never mended
by guessing (MOD-4).
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from graph_task_factory.engine.llm.base import T

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)


class NoFit(ValueError):
    """The model's text is not an answer of the schema asked for."""


def json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """The schema to send. Pydantic's own, which says `additionalProperties: false`
    for a model that forbids unknown fields, less every `maxLength`.

    A provider that enforces a schema turns it into a grammar, and a length becomes a
    count of repetitions: Ollama 0.17 refused a field of at most 4,000 characters
    ("number of repetitions exceeds sane defaults") and answered every request with
    HTTP 500. A length bounds what is kept, not what may be written, so it is held
    where every answer is validated against the model itself, and nowhere else."""
    return _without_lengths(schema.model_json_schema())


def _without_lengths(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _without_lengths(v) for k, v in node.items() if k != "maxLength"}
    if isinstance(node, list):
        return [_without_lengths(v) for v in node]
    return node


def instruction(schema: type[BaseModel]) -> str:
    """What to tell a model that enforces no schema itself."""
    return (
        "Answer with one JSON object and nothing else: no prose, no code fence. "
        f"It must match this JSON schema:\n{json.dumps(json_schema(schema))}"
    )


def extract_json(text: str) -> str:
    """The JSON object in a model's reply.

    Removes a "thinking" block and a code fence, which models add though told
    not to, then takes the outermost braces. This finds the answer in a reply;
    it does not repair one. What comes out is validated like any other answer.
    """
    cleaned = _THINK.sub("", text).strip()
    # A code fence, taken off by hand: as a pattern, a reply of spaces or lines after its opening took
    # longer the more of them there were, by a cube.
    if cleaned.startswith("```") and cleaned.endswith("```") and len(cleaned) >= 6:
        inner = cleaned[3:-3]
        if inner[:4].lower() == "json":
            inner = inner[4:]
        cleaned = inner.strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise NoFit("the reply holds no JSON object")
    return cleaned[start : end + 1]


def parse(text: str, schema: type[T]) -> T:
    """`text` as an instance of `schema`, or `NoFit` saying why not."""
    try:
        return schema.model_validate_json(extract_json(text))
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'answer'}: {err['msg']}" for err in e.errors()[:3]
        )
        raise NoFit(problems) from e
