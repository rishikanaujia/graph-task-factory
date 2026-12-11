"""Named errors the engine raises for callers to handle.

A caller that can do something about a failure (report it, fail a task, try a
repair) catches one of these. Anything else is a bug and is left to surface.
"""

from __future__ import annotations

from enum import StrEnum


class EngineError(Exception):
    """Base of every error the engine raises on purpose."""


class Failure(StrEnum):
    """Why a source database could not be used, in terms that are the same for every database type.

    A connector decides this from what its driver said, because only it knows
    the driver's codes. `OTHER` is for what it could not place; it is never
    guessed into another.
    """

    NAME_NOT_FOUND = "name_not_found"
    NO_ANSWER = "no_answer"
    NOT_ENCRYPTED = "not_encrypted"
    SIGN_IN_REFUSED = "sign_in_refused"
    NOT_FOUND = "not_found"
    TOO_LONG = "too_long"
    OTHER = "other"


class ConnectorError(EngineError):
    """A source database could not be reached, or refused or failed a query.

    The message is safe to show: it never contains a password. Build it with
    `scrub`-ed text when it quotes what the database said.
    """

    def __init__(self, message: str, kind: Failure = Failure.OTHER) -> None:
        super().__init__(message)
        self.kind = kind


class UnsupportedDatabase(ConnectorError):
    """No connector exists for the requested database type."""


class LLMError(EngineError):
    """A model could not be reached, or its answer did not fit the schema."""


class GraphError(EngineError):
    """A graph store could not be written, opened or read."""


class BuildStopped(EngineError):
    """A graph build was stopped on purpose, by whoever was watching its progress.

    Raised by a progress function, not by the engine: the build removes what it
    had written and lets this through, and the store in use is as it was.
    """


class RunStopped(EngineError):
    """A run was stopped on purpose, between two attempts at a task.

    The task that was being worked is not decided, and nothing of it is kept:
    a run that carries on works it again from its start.
    """


class SqlError(EngineError):
    """SQL written by a model could not be read as one statement."""
