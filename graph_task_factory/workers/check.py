"""Say what is unsafe in this service's configuration, without starting it (docs/product/R7.md).

    python -m graph_task_factory.workers.check worker     # the short-jobs worker
    python -m graph_task_factory.workers.check builder
    python -m graph_task_factory.workers.check runner
    python -m graph_task_factory.workers.check reader

Run where the service runs, with its environment. It prints every finding and
exits 1 if there is one, whatever GTF_ENVIRONMENT is: it answers "would this
start in production?". No finding holds a secret's value.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from graph_task_factory.utils.jobs import BUILD_QUEUE, RUN_QUEUE, SHORT_QUEUE
from graph_task_factory.workers import production
from graph_task_factory.workers.settings import DATA_DIR_ENV, SettingsError, WorkerSettings

QUEUE_OF = {"worker": SHORT_QUEUE, "builder": BUILD_QUEUE, "runner": RUN_QUEUE}
# The same setting the reader itself reads; named here so that this command needs none of the reader's imports.
READER_TOKEN_ENV = "GTF_READER_TOKEN"  # noqa: S105  (a setting's name)


def findings(service: str, env: Mapping[str, str], ask_database: bool = True) -> list[str]:
    """What is unsafe for one service in this environment. Raises `SettingsError` when a setting cannot be read."""
    if service == "reader":
        folder = Path(env[DATA_DIR_ENV].strip()) if env.get(DATA_DIR_ENV, "").strip() else None
        return production.reader_findings(folder, env.get(READER_TOKEN_ENV, "").strip())
    gateway = env.get(production.GATEWAY_ENV, "").strip()
    settings = WorkerSettings.from_env(env)
    found = production.worker_findings(settings, {QUEUE_OF[service]}, gateway)
    return found + (production.account_findings(settings) if ask_database else [])


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m graph_task_factory.workers.check", description=__doc__)
    parser.add_argument("service", choices=[*QUEUE_OF, "reader"])
    args = parser.parse_args(argv)
    try:
        found = findings(args.service, os.environ if env is None else env)
    except SettingsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if not found:
        print(f"Nothing unsafe was found in the {args.service}'s configuration.")
        return 0
    print(f"The {args.service} would not start in production:")
    for finding in found:
        print(f"  - {finding}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
