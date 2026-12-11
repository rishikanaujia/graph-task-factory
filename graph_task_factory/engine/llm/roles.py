"""Which model each agent role uses, and a check that it answers.

A role's client is built from its own setting. A role whose model cannot be
used fails when it is asked; it is never served by another provider (MOD-3).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from graph_task_factory.engine.config import ModelSettings, Provider, RoleModel
from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm.base import LLMClient, Role
from graph_task_factory.engine.llm.litellm import LiteLLMClient
from graph_task_factory.engine.llm.ollama import OllamaClient


def client_for(chosen: RoleModel, settings: ModelSettings) -> LLMClient:
    """A client for one provider and model. Raises `LLMError` when it cannot be configured."""
    if chosen.provider is Provider.LITELLM:
        return LiteLLMClient(
            settings.litellm_base_url,
            settings.litellm_api_key,
            chosen.model,
            max_output_tokens=settings.max_output_tokens,
            request_timeout_sec=settings.request_timeout_sec,
            connect_timeout_sec=settings.connect_timeout_sec,
        )
    return OllamaClient(
        settings.ollama_base_url,
        chosen.model,
        num_ctx=settings.ollama_num_ctx,
        num_predict=settings.ollama_num_predict,
        think=settings.ollama_think,
        request_timeout_sec=settings.request_timeout_sec,
        connect_timeout_sec=settings.connect_timeout_sec,
    )


def clients_for_roles(settings: ModelSettings) -> dict[Role, LLMClient]:
    """One client per role. Roles that share a provider and model share a client."""
    built: dict[RoleModel, LLMClient] = {}
    clients = {}
    for role in Role:
        chosen = settings.for_role(role)
        if chosen not in built:
            built[chosen] = client_for(chosen, settings)
        clients[role] = built[chosen]
    return clients


class _Ready(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    word: str


@dataclass(frozen=True)
class RoleCheck:
    role: Role
    provider: str
    model: str
    ok: bool
    # How the answer was obtained, or why none was.
    detail: str
    seconds: float


def check_roles(settings: ModelSettings) -> list[RoleCheck]:
    """Send one tiny structured request per role and say whether each answered.

    A role that cannot even be configured is reported as failed, with the
    reason, and the others are still checked.
    """
    results = []
    answered: dict[RoleModel, RoleCheck] = {}
    for role in Role:
        chosen = settings.for_role(role)
        if chosen in answered:
            # The same model was already asked for another role.
            earlier = answered[chosen]
            results.append(RoleCheck(role, earlier.provider, earlier.model, earlier.ok, earlier.detail, 0.0))
            continue
        started = time.monotonic()
        try:
            client = client_for(chosen, settings)
            answer = client.generate(
                system="You follow instructions exactly.",
                prompt='Set "ok" to true and "word" to the word ready.',
                schema=_Ready,
            )
            ok = answer.ok and answer.word.strip().lower() == "ready"
            way = getattr(client, "last_way", None)
            detail = f"answered by {way}" if ok else f"answered, but not as asked: {answer.model_dump()}"
        except LLMError as e:
            ok, detail = False, str(e)
        check = RoleCheck(
            role,
            chosen.provider.value,
            chosen.model or "(none named)",
            ok,
            detail,
            time.monotonic() - started,
        )
        answered[chosen] = check
        results.append(check)
    return results
