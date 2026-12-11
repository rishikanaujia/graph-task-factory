"""Asking the reader about a graph (docs/platform/P4.md) and about a task's package (docs/platform/P6.md).

The API never opens a graph store: it may not import the engine, and an open
store is held whole in memory. It decides who may see a graph, finds the
connection's current build in its own database, and asks the reader, a
service inside the installation, for that connection and build by id.

What the reader answers is checked against the agreed shapes
(`utils/graph_view.py`) before any of it is passed on. When the reader cannot
be reached the pages say the graph cannot be read just now; nothing else stops
working.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from graph_task_factory.server.errors import ApiError
from graph_task_factory.utils.package_view import (
    ArchiveItem,
    ArchiveRequest,
    CheckRequest,
    CheckResult,
    ExportRequest,
    PackageCheck,
    PackageView,
)

log = logging.getLogger(__name__)

# Seconds the reader is given. A guess: opening the development database's store took
# 0.7 seconds and every question after that a tenth; a store at the cap on values is a few times that.
_TIMEOUT = 15.0

_UNAVAILABLE = "The graph cannot be read just now. Try again in a moment."
_PACKAGE_UNAVAILABLE = "Tasks cannot be read just now. Try again in a moment."


def unavailable() -> ApiError:
    return ApiError(503, "graph_unavailable", _UNAVAILABLE)


class PackageUnreadable(Exception):
    """A task's package is not there or cannot be read. The message says which, for the task's page."""


class GraphReader(Protocol):
    def ask[T: BaseModel](
        self, connection_id: uuid.UUID, build_id: uuid.UUID, question: str, shape: type[T], **params: Any
    ) -> T:
        """Put one question about a build's graph. Raises `ApiError` when it cannot be answered."""

    def package(self, connection_id: uuid.UUID, run_id: uuid.UUID, task_id: uuid.UUID, rows: int) -> PackageView:
        """A task's package, with at most `rows` rows of its result.

        Raises `PackageUnreadable` when it is missing or damaged, and `ApiError`
        when the reader cannot be asked at all.
        """

    def archive(self, items: list[ArchiveItem], strict: bool, manifest: dict[str, Any] | None = None) -> bytes:
        """The packages named, as one zip archive. With `strict`, raises `PackageUnreadable` for one that cannot
        be read; without, such a package is left out and listed as left out. With a `manifest`, it is a frozen
        version's: every package must be there and as the version recorded it."""

    def export(self, wanted: ExportRequest) -> bytes:
        """A frozen version as benchmark-style records, in one zip archive. Raises `PackageUnreadable` when a
        package is missing, damaged or not as the version recorded it."""

    def check(self, items: list[ArchiveItem]) -> list[PackageCheck]:
        """What each package named is, without its contents: its result's hash and its tables' states, or why
        it cannot be read. Raises `ApiError` when the reader cannot be asked."""


class NoReader:
    """What the API has when no reader is configured: every question is refused, plainly."""

    def ask[T: BaseModel](
        self, connection_id: uuid.UUID, build_id: uuid.UUID, question: str, shape: type[T], **params: Any
    ) -> T:
        log.error("a graph was asked for and GTF_READER_URL is not set")
        raise unavailable()

    def package(self, connection_id: uuid.UUID, run_id: uuid.UUID, task_id: uuid.UUID, rows: int) -> PackageView:
        log.error("a task's package was asked for and GTF_READER_URL is not set")
        raise ApiError(503, "tasks_unavailable", _PACKAGE_UNAVAILABLE)

    def archive(self, items: list[ArchiveItem], strict: bool, manifest: dict[str, Any] | None = None) -> bytes:
        log.error("an archive of packages was asked for and GTF_READER_URL is not set")
        raise ApiError(503, "tasks_unavailable", _PACKAGE_UNAVAILABLE)

    def export(self, wanted: ExportRequest) -> bytes:
        log.error("an export was asked for and GTF_READER_URL is not set")
        raise ApiError(503, "tasks_unavailable", _PACKAGE_UNAVAILABLE)

    def check(self, items: list[ArchiveItem]) -> list[PackageCheck]:
        log.error("packages were to be checked and GTF_READER_URL is not set")
        raise ApiError(503, "tasks_unavailable", _PACKAGE_UNAVAILABLE)


class HttpReader:
    def __init__(self, client: httpx.Client, token: str) -> None:
        # The client's base address is the reader's. Replaced in tests by one that calls a reader in this process.
        self._client, self._token = client, token

    @classmethod
    def at(cls, url: str, token: str) -> HttpReader:
        return cls(httpx.Client(base_url=url, timeout=_TIMEOUT), token)

    def ask[T: BaseModel](
        self, connection_id: uuid.UUID, build_id: uuid.UUID, question: str, shape: type[T], **params: Any
    ) -> T:
        wanted = {k: v for k, v in params.items() if v is not None}
        try:
            answer = self._client.get(
                f"/v1/stores/{connection_id}/{build_id}/{question}",
                params=wanted,
                headers={"Authorization": f"Bearer {self._token}"},
            )
        except httpx.HTTPError as e:
            log.error("the reader did not answer: %s", type(e).__name__)
            raise unavailable() from None
        if answer.status_code == 200:
            try:
                return shape.model_validate(answer.json())
            except (ValidationError, ValueError) as e:
                # A reader of another version, most likely. Not passed on half-understood.
                log.error("the reader's answer to %s was not in the agreed shape: %s", question, type(e).__name__)
                raise unavailable() from None
        try:
            problem = answer.json()["error"]
            code, message = str(problem["code"]), str(problem["message"])
        except (ValueError, KeyError, TypeError):
            code, message = "", ""
        if answer.status_code == 404 and code == "not_in_graph":
            raise ApiError(404, "not_in_graph", message)
        if code in ("no_store", "store_unreadable"):
            # The record says there is a graph and its files are gone or cannot be read. Building again mends both.
            raise ApiError(409, "graph_unreadable", "This connection's graph cannot be read. Build it again.")
        # A refused token included: that is this installation's set-up, and nothing the person asking can mend.
        log.error("the reader answered %s to %s (%s)", answer.status_code, question, code or "no code")
        raise unavailable()

    def package(self, connection_id: uuid.UUID, run_id: uuid.UUID, task_id: uuid.UUID, rows: int) -> PackageView:
        failed = ApiError(503, "tasks_unavailable", _PACKAGE_UNAVAILABLE)
        try:
            answer = self._client.get(
                f"/v1/packages/{connection_id}/{run_id}/{task_id}",
                params={"rows": rows},
                headers={"Authorization": f"Bearer {self._token}"},
            )
        except httpx.HTTPError as e:
            log.error("the reader did not answer: %s", type(e).__name__)
            raise failed from None
        if answer.status_code == 200:
            try:
                return PackageView.model_validate(answer.json())
            except (ValidationError, ValueError) as e:
                log.error("the reader's package was not in the agreed shape: %s", type(e).__name__)
                raise failed from None
        try:
            problem = answer.json()["error"]
            code, message = str(problem["code"]), str(problem["message"])
        except (ValueError, KeyError, TypeError):
            code, message = "", ""
        if code in ("no_package", "package_unreadable"):
            raise PackageUnreadable(message)
        log.error("the reader answered %s to a package (%s)", answer.status_code, code or "no code")
        raise failed

    def check(self, items: list[ArchiveItem]) -> list[PackageCheck]:
        failed = ApiError(503, "tasks_unavailable", _PACKAGE_UNAVAILABLE)
        try:
            answer = self._client.post(
                "/v1/packages/check",
                json=CheckRequest(items=items).model_dump(mode="json"),
                headers={"Authorization": f"Bearer {self._token}"},
            )
        except httpx.HTTPError as e:
            log.error("the reader did not answer: %s", type(e).__name__)
            raise failed from None
        if answer.status_code != 200:
            log.error("the reader answered %s to a check of packages", answer.status_code)
            raise failed
        try:
            return CheckResult.model_validate(answer.json()).checks
        except (ValidationError, ValueError) as e:
            log.error("the reader's check of packages was not in the agreed shape: %s", type(e).__name__)
            raise failed from None

    def archive(self, items: list[ArchiveItem], strict: bool, manifest: dict[str, Any] | None = None) -> bytes:
        return self._zip("/v1/archives", ArchiveRequest(items=items, strict=strict, manifest=manifest))

    def export(self, wanted: ExportRequest) -> bytes:
        return self._zip("/v1/exports", wanted)

    def _zip(self, path: str, wanted: BaseModel) -> bytes:
        """Ask the reader for an archive. Raises `PackageUnreadable` for a package it refuses, and `ApiError`
        when it cannot be asked or what it is asked for is not allowed."""
        failed = ApiError(503, "tasks_unavailable", _PACKAGE_UNAVAILABLE)
        try:
            answer = self._client.post(
                path, json=wanted.model_dump(mode="json"), headers={"Authorization": f"Bearer {self._token}"}
            )
        except httpx.HTTPError as e:
            log.error("the reader did not answer: %s", type(e).__name__)
            raise failed from None
        if answer.status_code == 200 and answer.headers.get("content-type", "").startswith("application/zip"):
            return answer.content
        try:
            problem = answer.json()["error"]
            code, message = str(problem["code"]), str(problem["message"])
        except (ValueError, KeyError, TypeError):
            code, message = "", ""
        if code in ("no_package", "package_unreadable", "package_changed"):
            raise PackageUnreadable(message)
        if code == "invalid_export":
            raise ApiError(422, code, message)
        log.error("the reader answered %s to an archive (%s)", answer.status_code, code or "no code")
        raise failed


def make_reader(url: str, token: str) -> GraphReader:
    return HttpReader.at(url, token) if url else NoReader()
