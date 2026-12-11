"""Connections to the platform database.

Its address comes from the environment and holds a password, so it is never
logged and never put in an error message.
"""

from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

URL_ENV = "GTF_DATABASE_URL"


class DatabaseNotConfigured(Exception):
    """No address was given for the platform database."""


def make_engine(url: str) -> Engine:
    if not url:
        raise DatabaseNotConfigured(f"Set {URL_ENV} to the platform database's address")
    # pool_pre_ping: a connection the server dropped is replaced, not handed to a request.
    # hide_parameters: a statement that fails is logged without what it bound, which may be a password's
    # hash, a token's, a sealed secret, or the text of a note or an edit.
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    # expire_on_commit off: a response is built from objects after the commit that saved them.
    return sessionmaker(engine, expire_on_commit=False)
