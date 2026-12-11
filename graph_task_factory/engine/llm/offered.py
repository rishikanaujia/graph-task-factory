"""What each provider offers: the names of the models it can be asked for.

A workspace chooses a model for each role from what the installation's
providers offer (docs/platform/P7.md), so the installation has to be able to
say what that is. The gateway is asked for its models the way any
OpenAI-compatible service is (`GET /models`); the local server for the models
it has pulled (`GET /api/tags`).

Asking can fail, and a failure is an answer too: the provider is listed with
why its models are not known, in words that hold no address and no key. Nothing
here raises for a provider that cannot be reached.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from graph_task_factory.engine.config import ModelSettings, Provider

# Seconds a provider is given to list its models. A guess: a list is small, and a provider that
# takes longer than this to give one is not one to wait on while a service starts.
LIST_TIMEOUT_SEC = 10.0
# The most names kept from one provider. A guess: a gateway can front hundreds of models.
MAX_MODELS = 500


@dataclass(frozen=True)
class Offered:
    """One provider's models, or why they are not known."""

    provider: Provider
    models: tuple[str, ...] = ()
    # Empty when the models were listed. Otherwise a sentence, with no address and no key in it.
    problem: str = ""


def _names(items: object, key: str) -> tuple[str, ...]:
    found = (
        {str(item[key]) for item in items if isinstance(item, dict) and item.get(key)}
        if isinstance(items, list)
        else set()
    )
    return tuple(sorted(found))[:MAX_MODELS]


def _ask(client: httpx.Client, path: str, what: str) -> tuple[object | None, str]:
    """The JSON a provider answered with, or why there is none."""
    try:
        answer = client.get(path)
    except httpx.TimeoutException:
        return None, f"{what} did not answer in time."
    except httpx.HTTPError as e:
        return None, f"{what} could not be reached ({type(e).__name__})."
    if answer.status_code in (401, 403):
        return None, f"{what} refused this installation's key."
    if answer.status_code >= 400:
        return None, f"{what} answered {answer.status_code} when asked for its models."
    try:
        return answer.json(), ""
    except ValueError:
        return None, f"{what}'s list of models was not in the expected form."


def offered(settings: ModelSettings, transport: httpx.BaseTransport | None = None) -> list[Offered]:
    """What the gateway and the local server offer, each listed or with why not. `transport` is replaced in tests."""
    timeout = httpx.Timeout(LIST_TIMEOUT_SEC, connect=min(settings.connect_timeout_sec, LIST_TIMEOUT_SEC))
    found = []

    if not settings.litellm_base_url:
        found.append(Offered(Provider.LITELLM, problem="No model gateway is set up on this installation."))
    else:
        key = settings.litellm_api_key.get_secret_value()
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        with httpx.Client(
            base_url=settings.litellm_base_url.rstrip("/"), headers=headers, timeout=timeout, transport=transport
        ) as client:
            data, problem = _ask(client, "/models", "The model gateway")
        models = _names(data.get("data") if isinstance(data, dict) else None, "id")
        if not problem and not models:
            problem = "The model gateway listed no models."
        found.append(Offered(Provider.LITELLM, models, problem))

    with httpx.Client(base_url=settings.ollama_base_url.rstrip("/"), timeout=timeout, transport=transport) as client:
        data, problem = _ask(client, "/api/tags", "The local model server")
    models = _names(data.get("models") if isinstance(data, dict) else None, "name")
    if not problem and not models:
        problem = "The local model server has no model."
    found.append(Offered(Provider.OLLAMA, models, problem))
    return found
