"""Alembic's entry point for the platform database.

The address comes from GTF_DATABASE_URL. A caller that already holds a
connection (the tests, which migrate a schema of their own) passes it in
`config.attributes["connection"]`.
"""

from __future__ import annotations

import os

from sqlalchemy import create_engine

from alembic import context
from graph_task_factory.dal.db import URL_ENV
from graph_task_factory.dal.models import Base

target_metadata = Base.metadata


def run() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        return
    url = os.environ.get(URL_ENV, "")
    if not url:
        raise SystemExit(f"Set {URL_ENV} to the platform database's address")
    engine = create_engine(url)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Migrations are run against a database; offline mode is not supported")
run()
