"""What `celery -A graph_task_factory.workers.main:app worker` loads: the application, set from the environment.

Kept apart from `app.py` so that importing the jobs never needs the
environment to be in place.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping, Sequence

from graph_task_factory.utils.production import (
    DEVELOPMENT_NOTICE,
    PRODUCTION,
    UnsafeConfiguration,
    refuse_if_unsafe,
)
from graph_task_factory.workers.app import make_app
from graph_task_factory.workers.production import (
    GATEWAY_ENV,
    WORKER,
    account_findings,
    queues_named,
    worker_findings,
)
from graph_task_factory.workers.settings import WorkerSettings

log = logging.getLogger(__name__)


def checked(env: Mapping[str, str], argv: Sequence[str]) -> WorkerSettings:
    """The worker's settings, refused in production when they are unsafe (docs/product/R7.md)."""
    settings = WorkerSettings.from_env(env)
    if settings.environment == PRODUCTION:
        found = worker_findings(settings, queues_named(argv), env.get(GATEWAY_ENV, "").strip())
        found += account_findings(settings)
        refuse_if_unsafe(WORKER, settings.environment, found)
    else:
        log.warning(DEVELOPMENT_NOTICE)
    return settings


try:
    app = make_app(checked(os.environ, sys.argv))
except UnsafeConfiguration as unsafe:
    # Said plainly and without a traceback: this is the person's to mend, not a fault in the program.
    print(unsafe, file=sys.stderr)
    raise SystemExit(1) from None
