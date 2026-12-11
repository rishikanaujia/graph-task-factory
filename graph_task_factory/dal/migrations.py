"""Which migration the platform database is at, and which this version of the code needs.

Used by the production check: an API that starts on tables older or newer
than its code fails on the first request that touches what differs.
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

# The migrations sit beside the package: in the repository, and in the image.
SCRIPTS = Path(__file__).resolve().parents[2] / "alembic"


def needed() -> str | None:
    """The migration this version of the code needs, or None when the migrations are not where they should be."""
    if not SCRIPTS.is_dir():
        return None
    config = Config()
    config.set_main_option("script_location", str(SCRIPTS))
    return ScriptDirectory.from_config(config).get_current_head()


def known(revision: str) -> bool:
    """Whether a migration is one this version of the code has: false for one made by a newer version."""
    if not SCRIPTS.is_dir() or not revision:
        return False
    config = Config()
    config.set_main_option("script_location", str(SCRIPTS))
    try:
        return ScriptDirectory.from_config(config).get_revision(revision) is not None
    except CommandError:
        return False


def current(db: Session) -> str | None:
    """The migration the database is at, or None when it has never been migrated."""
    try:
        with db.begin_nested():
            return db.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except ProgrammingError:
        return None
