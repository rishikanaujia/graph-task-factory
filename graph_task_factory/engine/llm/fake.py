"""A scripted model for tests: returns pre-set answers in order.

The engine's tests must run with no model, key or network. A test builds a
`ScriptedLLM` with the answers its scenario needs, runs the code under test,
and can then read `calls` to check what the code asked.

It fails loudly when asked for more answers than it was given, or for a schema
the next answer does not fit: a test that asks an unexpected question should
break, not receive something plausible.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm.base import T


@dataclass(frozen=True)
class Call:
    system: str
    prompt: str
    schema: type[BaseModel]


@dataclass
class ScriptedLLM:
    """`answers` are returned one per call. Each is a model instance, a dict to
    be validated against the schema asked for, or an exception to raise (to
    script a model that cannot be reached)."""

    answers: list[BaseModel | dict | Exception]
    provider: str = "scripted"
    model: str = "scripted"
    calls: list[Call] = field(default_factory=list)

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        self.calls.append(Call(system=system, prompt=prompt, schema=schema))
        if len(self.calls) > len(self.answers):
            raise LLMError(f"ScriptedLLM was asked for answer {len(self.calls)} but has {len(self.answers)}")
        answer = self.answers[len(self.calls) - 1]
        if isinstance(answer, Exception):
            raise answer
        try:
            if isinstance(answer, dict):
                return schema.model_validate(answer)
            if not isinstance(answer, schema):
                raise LLMError(
                    f"Scripted answer {len(self.calls)} is a {type(answer).__name__}, "
                    f"but {schema.__name__} was asked for"
                )
            return answer
        except ValidationError as e:
            raise LLMError(f"Scripted answer {len(self.calls)} does not fit {schema.__name__}: {e}") from e

    @property
    def remaining(self) -> int:
        """Answers not yet used. A test asserts 0 to show nothing was skipped."""
        return len(self.answers) - len(self.calls)


@dataclass
class KeyedLLM:
    """A stand-in that answers by what it is asked, for tests where the order of calls is not the point.

    `answers` maps a piece of text to an answer. A call is answered by the
    first key found in its prompt; `default`, when given, answers the rest. A
    call no key matches and no default covers fails loudly, like `ScriptedLLM`.
    An answer may be an exception to raise.
    """

    answers: dict[str, BaseModel | dict | Exception]
    default: BaseModel | dict | Exception | None = None
    provider: str = "scripted"
    model: str = "scripted"
    calls: list[Call] = field(default_factory=list)

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        self.calls.append(Call(system=system, prompt=prompt, schema=schema))
        answer = next((a for key, a in self.answers.items() if key in prompt), self.default)
        if answer is None:
            raise LLMError(f"KeyedLLM has no answer for a prompt starting {prompt[:60]!r}")
        if isinstance(answer, Exception):
            raise answer
        try:
            return schema.model_validate(answer if isinstance(answer, dict) else answer.model_dump())
        except ValidationError as e:
            raise LLMError(f"The keyed answer does not fit {schema.__name__}: {e}") from e
