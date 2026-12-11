"""The workers' Celery application: the jobs, by name, and how they are run.

    celery -A graph_task_factory.workers.main:app worker

A job's message carries the id of a record and nothing else. The record says
what to do and receives the result, so the queue needs no result store, and a
message delivered twice does no harm: the record can be claimed once.

- Messages are JSON only. Celery's other formats can carry code.
- A message is acknowledged after its job, not before, so a worker that dies
  mid-job leaves the message to be delivered again. By then the record has
  usually timed out, and the second delivery finds nothing to claim.
- A test or a build that runs past its limit is stopped. Its record is then
  read as "did not finish"; nothing has to tidy it. Each job names its own
  limit and there is none for all, because a run has none: it is as long as
  its tasks and its models make it, and one that dies is carried on.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

from celery import Celery
from celery.signals import worker_ready
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal import builds, data_checks, evaluations, runs, task_edits
from graph_task_factory.dal.db import make_engine, make_session_factory
from graph_task_factory.engine.config import ModelSettings
from graph_task_factory.utils.jobs import (
    BUILD_GRAPH,
    CHECK_DATA,
    CHECK_EDIT,
    EVALUATE,
    QUEUES,
    REFRESH_MODELS,
    REMOVE_STORES,
    RUN_TASKS,
    SEND_EMAIL_LINK,
    TEST_CONNECTION,
)
from graph_task_factory.workers.builds import run_build, run_removals
from graph_task_factory.workers.connection_tests import run_connection_test
from graph_task_factory.workers.data_checks import follow_build, run_data_check
from graph_task_factory.workers.edits import check_edit
from graph_task_factory.workers.edits import clients_of as edit_clients_of
from graph_task_factory.workers.email_links import send_link
from graph_task_factory.workers.evaluations import run_evaluation, solvers_of
from graph_task_factory.workers.mail import SMTP_TIMEOUT
from graph_task_factory.workers.runs import clients_of, report_models, report_offers, run_run
from graph_task_factory.workers.settings import WorkerSettings

log = logging.getLogger(__name__)

# Seconds past the point where a test is given up on before its job is stopped
# outright. A guess: long enough that the job's own limits normally end it first.
_GRACE = 30


def make_app(
    settings: WorkerSettings,
    session_factory: sessionmaker[Session] | None = None,
    build_options: dict[str, Any] | None = None,
    run_options: dict[str, Any] | None = None,
    evaluation_options: dict[str, Any] | None = None,
    edit_options: dict[str, Any] | None = None,
    check_options: dict[str, Any] | None = None,
    model_settings: ModelSettings | None = None,
    offer_options: dict[str, Any] | None = None,
    mail_options: dict[str, Any] | None = None,
    **test_options: Any,
) -> Celery:
    """The application for `settings`.

    `session_factory`, `build_options`, `run_options`, `evaluation_options`, `edit_options`, `check_options`,
    `model_settings`, `offer_options`, `mail_options` and `test_options` are replaced in tests.
    """
    app = Celery("gtf-workers", broker=settings.queue_url)
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        task_ignore_result=True,
        task_acks_late=True,
        # A worker takes jobs and nothing else from the queue: not commands to shut down, to change what it
        # listens to or to report on itself, which anyone holding the queue's password could otherwise send.
        worker_enable_remote_control=False,
        # One job at a time for each worker process: a job here is a person waiting.
        worker_prefetch_multiplier=1,
        # Where a job is taken from follows its name, here as where the API sends it.
        task_routes={name: {"queue": queue} for name, queue in QUEUES.items()},
        broker_connection_retry_on_startup=True,
        # The job logs through the standard library; Celery is not to replace its handlers.
        worker_hijack_root_logger=False,
    )
    if not settings.secrets_private_key:
        log.warning("No private key is set: every connection test will end as 'secret unreadable'")

    # Every job is declared with shared=False. Celery otherwise offers a job to every application
    # made in the process, and the first one declared under a name wins: a second application
    # (there is one for each test) would run the first one's job, with the first one's settings.
    made: list[sessionmaker[Session]] = [session_factory] if session_factory is not None else []

    def sessions() -> sessionmaker[Session]:
        # Made on first use, which is inside a worker process: a database
        # connection opened before Celery forks would be shared by the children.
        if not made:
            made.append(make_session_factory(make_engine(settings.database_url)))
        return made[0]

    short = settings.patience.running.seconds + _GRACE

    @app.task(name=TEST_CONNECTION, shared=False, time_limit=short)
    def test_connection(test_id: str) -> None:
        run_connection_test(sessions(), uuid.UUID(test_id), settings, **test_options)

    # A build is stopped outright a little after the point where it is read as having taken too long.
    @app.task(name=BUILD_GRAPH, shared=False, time_limit=int(settings.build_patience.longest.total_seconds()) + _GRACE)
    def build(build_id: str) -> None:
        # A deleted connection's files first, so that a removal whose message was lost is not left for ever.
        run_removals(sessions(), settings)
        run_build(sessions(), uuid.UUID(build_id), settings, **(build_options or {}))
        # A build is when it is learned that the data moved: the connection's tasks are checked after it.
        try:
            following = follow_build(sessions(), uuid.UUID(build_id), settings)
            if following is not None:
                check_data.apply_async(args=[str(following)])
        except Exception as e:
            # The build stands whatever becomes of the check that would have followed it.
            log.error("the check that follows build %s could not be asked for: %s", build_id, type(e).__name__)

    # No time limit: a check is as long as its tasks make it. One that dies is found by its silence.
    @app.task(name=CHECK_DATA, shared=False)
    def check_data(check_id: str) -> None:
        run_data_check(sessions(), uuid.UUID(check_id), settings, **(check_options or {}))

    # A mail is sent within the mail server's timeout, with room for the database on either side.
    @app.task(name=SEND_EMAIL_LINK, shared=False, time_limit=SMTP_TIMEOUT * 3 + _GRACE)
    def send_email_link(link_id: str) -> None:
        send_link(sessions(), uuid.UUID(link_id), settings.mail, **(mail_options or {}))

    @app.task(name=REMOVE_STORES, shared=False, time_limit=short)
    def remove_stores(connection_id: str) -> None:
        run_removals(sessions(), settings)

    def takes(job: str) -> bool:
        """Whether this worker takes the queue a job is sent to, wherever the routes send it."""
        return app.conf.task_routes[job]["queue"] in app.amqp.queues.consume_from

    def models() -> ModelSettings:
        # Read from this service's environment, and only by a worker that takes runs:
        # no other service is given the models' address or key.
        return model_settings if model_settings is not None else ModelSettings.from_env(os.environ)

    # No time limit: a run is as long as its tasks and its models make it, it can be
    # cancelled, and one that dies is found by its silence and carried on.
    @app.task(name=RUN_TASKS, shared=False)
    def run_tasks(run_id: str) -> None:
        options = dict(run_options or {})
        # In tests, a function that gives the scripted models.
        scripted = options.pop("clients", None)
        chosen = (lambda _run: scripted()) if scripted is not None else (lambda run: clients_of(models(), run))
        run_run(sessions(), uuid.UUID(run_id), settings, chosen, **options)

    # No time limit, as for a run and for the same reasons.
    @app.task(name=EVALUATE, shared=False)
    def evaluate(evaluation_id: str) -> None:
        options = dict(evaluation_options or {})
        # In tests, a function that gives the scripted solvers.
        scripted = options.pop("solvers", None)
        chosen = scripted if scripted is not None else (lambda evaluation: solvers_of(models(), evaluation))
        run_evaluation(sessions(), uuid.UUID(evaluation_id), settings, chosen, **options)

    # Stopped outright a little after the point where its record is read as not having finished.
    @app.task(name=CHECK_EDIT, shared=False, time_limit=int(settings.edit_patience.checking.total_seconds()) + _GRACE)
    def check_an_edit(edit_id: str) -> None:
        options = dict(edit_options or {})
        # In tests, a function that gives the scripted models.
        scripted = options.pop("clients", None)
        chosen = scripted if scripted is not None else (lambda edit: edit_clients_of(models(), edit))
        check_edit(sessions(), uuid.UUID(edit_id), settings, chosen, **options)

    @app.task(name=REFRESH_MODELS, shared=False, time_limit=short)
    def refresh_models(_about: str = "") -> None:
        """List again what each provider offers. Asked for by an owner; taken by the runner when it is free."""
        report_models(sessions(), models())
        report_offers(sessions(), models(), **(offer_options or {}))

    @worker_ready.connect(weak=False)
    def runner_ready(sender: Any = None, **_: Any) -> None:
        """A runner that has just started says which models it uses, and takes up every run left undone:
        those still queued, whose message may be lost, and those interrupted, which carry on."""
        if sender is None or sender.app is not app or not takes(RUN_TASKS):
            return
        try:
            report_models(sessions(), models())
            report_offers(sessions(), models(), **(offer_options or {}))
            with sessions()() as db:
                waiting = runs.to_carry_on(db, datetime.now(UTC), settings.run_patience)
            for run_id in waiting:
                run_tasks.apply_async(args=[str(run_id)])
            if waiting:
                log.info("took up %d runs left undone", len(waiting))
            with sessions()() as db:
                unevaluated = evaluations.to_carry_on(db, datetime.now(UTC), settings.run_patience)
            for evaluation_id in unevaluated:
                evaluate.apply_async(args=[str(evaluation_id)])
            if unevaluated:
                log.info("took up %d evaluations left undone", len(unevaluated))
            # An edit still queued is sent again: its message may be lost, and a second delivery claims nothing.
            with sessions()() as db:
                unchecked = task_edits.queued_ids(db)
            for edit_id in unchecked:
                check_an_edit.apply_async(args=[str(edit_id)])
            if unchecked:
                log.info("sent %d queued edits again", len(unchecked))
        except Exception as e:
            log.error("the runner could not report its models or look for runs left undone: %s", type(e).__name__)

    @worker_ready.connect(weak=False)
    def when_ready(sender: Any = None, **_: Any) -> None:
        """A builder that has just started finishes what a lost message would have left undone.

        Removals recorded and never carried out are carried out, and every
        build still queued is sent again: its message may have been lost with
        the queue, and a second delivery of one that was not finds nothing to
        claim. Workers that take no builds do neither.
        """
        if sender is None or sender.app is not app or not takes(BUILD_GRAPH):
            return
        try:
            run_removals(sessions(), settings)
            with sessions()() as db:
                waiting = builds.queued_ids(db)
            for build_id in waiting:
                build.apply_async(args=[str(build_id)])
            if waiting:
                log.info("sent %d queued builds again", len(waiting))
            # And every check of tasks' data still queued, for the same reason.
            with sessions()() as db:
                unchecked = data_checks.queued_ids(db)
            for check_id in unchecked:
                check_data.apply_async(args=[str(check_id)])
            if unchecked:
                log.info("sent %d queued data checks again", len(unchecked))
        except Exception as e:
            log.error("the builder could not look for work left undone: %s", type(e).__name__)

    return app
