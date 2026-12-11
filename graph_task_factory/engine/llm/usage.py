"""What model clients have used since they were last asked (docs/product/R6.md).

A client counts its own requests and tokens for as long as it lives
(`base.Usage`). Work that is stored as it goes needs what was used since the
last thing it stored: a `Meter` remembers each client's counts and gives the
difference.

Usage is given for each provider and model, not for each role: roles that use
the same model share one client, and its counts cannot be told apart by role.
A client with no counts of its own (a stand-in in a test) has used nothing
that can be counted, and is left out.

Requests that came back with no token count are counted as `unreported`, and
their tokens are in no total: a total is never shown as complete when it is not.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from graph_task_factory.engine.llm.base import Usage


@dataclass(frozen=True)
class Used:
    """What one provider's model was asked, over some stretch of work."""

    provider: str
    model: str
    requests: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # Requests that came back with no token count. Their tokens are in neither total.
    unreported: int = 0

    def plus(self, more: Used) -> Used:
        return Used(
            self.provider,
            self.model,
            self.requests + more.requests,
            self.prompt_tokens + more.prompt_tokens,
            self.completion_tokens + more.completion_tokens,
            self.unreported + more.unreported,
        )


class Meter:
    """Reads what a set of clients used since it was last read. Each client is counted once, however many
    roles share it."""

    def __init__(self, clients: Iterable[object | None]) -> None:
        self._clients: list[object] = []
        for client in clients:
            if client is not None and not any(client is held for held in self._clients):
                self._clients.append(client)
        self._seen: dict[int, Usage] = {id(c): self._now(c) for c in self._clients}

    @staticmethod
    def _now(client: object) -> Usage:
        counted = getattr(client, "usage", None)
        return counted.model_copy() if isinstance(counted, Usage) else Usage()

    def take(self) -> list[Used]:
        """What each provider's model was asked since the last call, most requests first. Models asked
        nothing since are left out."""
        found: dict[tuple[str, str], Used] = {}
        for client in self._clients:
            now, before = self._now(client), self._seen[id(client)]
            self._seen[id(client)] = now
            used = Used(
                provider=str(getattr(client, "provider", "")),
                model=str(getattr(client, "model", "")),
                requests=now.requests - before.requests,
                prompt_tokens=now.prompt_tokens - before.prompt_tokens,
                completion_tokens=now.completion_tokens - before.completion_tokens,
                unreported=now.unreported - before.unreported,
            )
            if used.requests <= 0:
                continue
            key = (used.provider, used.model)
            found[key] = found[key].plus(used) if key in found else used
        return sorted(found.values(), key=lambda u: (-u.requests, u.provider, u.model))
