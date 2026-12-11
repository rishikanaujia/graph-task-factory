"""Sending background jobs to the workers.

The API sends a job by name with the id of a record, and nothing else: no
secret and no customer data ever passes through the queue. The record is the
truth; the message only says "look at this one". The API never imports the
workers.

Sending is given a few seconds and no retries. A person is waiting for the
answer, and a job that could not be sent is recorded as such at once instead of
being left to look queued.
"""

from __future__ import annotations

import logging
from typing import Protocol

from celery import Celery

from graph_task_factory.utils.jobs import QUEUE_URL_ENV, QUEUES

log = logging.getLogger(__name__)

# Seconds to reach the queue. A guess: Redis on the same network answers in milliseconds.
_TIMEOUT = 3


class JobsUnavailable(Exception):
    """The job could not be handed to the queue."""


class Jobs(Protocol):
    def send(self, name: str, record_id: str) -> None:
        """Hand a job to the queue. Raises `JobsUnavailable` when that cannot be done."""

    def answers(self) -> bool:
        """Whether the queue can be reached now."""


class NoJobs:
    """What the API has when no queue is configured: every job is refused, plainly."""

    def send(self, name: str, record_id: str) -> None:
        raise JobsUnavailable(f"{QUEUE_URL_ENV} is not set")

    def answers(self) -> bool:
        return False


class CeleryJobs:
    def __init__(self, queue_url: str, queues: dict[str, str] | None = None) -> None:
        # Which queue each job goes to. Replaced in the test that shares a Redis with other things.
        self._queues = queues if queues is not None else QUEUES
        self._celery = Celery("gtf-api", broker=queue_url)
        self._celery.conf.update(
            task_serializer="json",
            accept_content=["json"],
            task_ignore_result=True,
            broker_connection_timeout=_TIMEOUT,
            broker_transport_options={"socket_connect_timeout": _TIMEOUT, "socket_timeout": _TIMEOUT},
        )

    def send(self, name: str, record_id: str) -> None:
        try:
            self._celery.send_task(name, args=[record_id], retry=False, queue=self._queues[name])
        except Exception as e:
            # Whatever the client library raised: its text can repeat the queue's
            # address, which holds a password, so only its kind is logged.
            log.error("job %s could not be sent: %s", name, type(e).__name__)
            raise JobsUnavailable("The job queue could not be reached") from None

    def answers(self) -> bool:
        try:
            with self._celery.connection_for_write() as connection:
                connection.ensure_connection(max_retries=0, timeout=_TIMEOUT)
            return True
        except Exception:
            return False


def make_jobs(queue_url: str) -> Jobs:
    return CeleryJobs(queue_url) if queue_url else NoJobs()
