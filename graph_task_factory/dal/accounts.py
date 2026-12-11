"""The platform database's account for the services, which owns nothing and is no superuser
(docs/product/R8.md, part 5).

Two accounts:

- **the owner**, who made the tables and runs the migrations. In the official
  PostgreSQL image this is a superuser, and a superuser can run commands on
  the database's machine (`COPY ... FROM PROGRAM`) and turn off the triggers
  that keep the audit log from being changed;
- **the services' account**, which the API, the workers and the admin command
  connect as. It may read and write the rows of the platform's tables, and add
  to the audit log and the record of cost, and nothing more: it owns no table,
  so it can drop none and alter none, triggers included; it is no superuser;
  it can make no role, no database and nothing in a schema.

`grant` makes the services' account, or brings it up to date, and gives it
those rights on every table there is. It is run by the owner after every
migration, so a table a migration adds is covered at once:

    python -m graph_task_factory.dal.accounts

reading GTF_DATABASE_URL (the owner's address), GTF_SERVICE_DB_ACCOUNT and
GTF_SERVICE_DB_PASSWORD from the environment.

`findings` says, for a connection made as the services are, whether its account
is one that production refuses: a superuser, or the owner of the tables.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from graph_task_factory.dal.db import URL_ENV

ACCOUNT_ENV, PASSWORD_ENV = "GTF_SERVICE_DB_ACCOUNT", "GTF_SERVICE_DB_PASSWORD"  # noqa: S105  (settings' names)
DEFAULT_ACCOUNT = "gtf_app"
# Tables whose rows are added and never changed or removed: the services may not even ask to.
# Triggers refuse it too; without the right, the refusal does not depend on a trigger being there.
ADDED_TO_ONLY = ("audit_log", "usage_lines", "model_prices")
# An account's name is put into SQL as a name, so it is held to plain letters, digits and underscores.
_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")


class AccountError(Exception):
    """The services' account cannot be made as asked. The message names the setting, never a password."""


def grant(engine: Engine, account: str, password: str, schema: str | None = None) -> None:
    """Make the services' account, or bring it up to date, as the owner. Changes nothing the account owns:
    it owns nothing. `schema` is the one the tables are in; the connection's own when not given."""
    if not _NAME.fullmatch(account):
        raise AccountError(f"{ACCOUNT_ENV} must be a name of lower-case letters, digits and underscores")
    if not password:
        raise AccountError(f"{PASSWORD_ENV} is not set")
    with engine.begin() as conn:
        owner, where = conn.execute(text("SELECT current_user, coalesce(:s, current_schema())"), {"s": schema}).one()
        if account == owner:
            raise AccountError(f"{ACCOUNT_ENV} names the account that owns the tables; the services need another")
        exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :a"), {"a": account}).first()
        name, place = _quoted(conn, account), _quoted(conn, where)
        if not exists:
            conn.execute(text(f"CREATE ROLE {name} LOGIN"))
        # A password cannot be a bound parameter of ALTER ROLE: it is quoted as a literal by the server's rules.
        literal = conn.execute(text("SELECT quote_literal(:p)"), {"p": password}).scalar_one()
        conn.execute(
            text(
                f"ALTER ROLE {name} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS "
                f"PASSWORD {literal}"
            )
        )
        database = _quoted(conn, conn.execute(text("SELECT current_database()")).scalar_one())
        conn.execute(text(f"GRANT CONNECT ON DATABASE {database} TO {name}"))
        conn.execute(text(f"GRANT USAGE ON SCHEMA {place} TO {name}"))
        conn.execute(text(f"REVOKE CREATE ON SCHEMA {place} FROM {name}"))
        conn.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {place} TO {name}"))
        conn.execute(text(f"REVOKE TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA {place} FROM {name}"))
        conn.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {place} TO {name}"))
        present = set(
            conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = :s AND tablename = ANY(:t)"),
                {"s": where, "t": list(ADDED_TO_ONLY)},
            ).scalars()
        )
        for table in sorted(present):
            conn.execute(text(f"REVOKE UPDATE, DELETE ON {place}.{_quoted(conn, table)} FROM {name}"))


def _quoted(conn: object, name: str) -> str:
    return conn.execute(text("SELECT quote_ident(:n)"), {"n": name}).scalar_one()  # type: ignore[attr-defined]


def findings(session_factory: sessionmaker[Session]) -> list[str]:
    """Why the account the services connect as is one production refuses, or nothing. Fails closed: an
    account that cannot be asked about is a finding."""
    try:
        with session_factory() as db:
            superuser, owns = db.execute(
                text(
                    "SELECT r.rolsuper, EXISTS (SELECT 1 FROM pg_tables t WHERE t.tableowner = current_user "
                    "AND t.tablename = 'audit_log') FROM pg_roles r WHERE r.rolname = current_user"
                )
            ).one()
    except SQLAlchemyError as e:
        # The driver's text can repeat the database's address, which holds its password.
        return [f"The platform database could not be asked which account this service is ({type(e).__name__})."]
    found = []
    if superuser:
        found.append(
            "This service connects to the platform database as a superuser, which can run commands on the "
            "database's machine. Connect as the services' account (GTF_SERVICE_DB_ACCOUNT), which the migration "
            "makes."
        )
    if owns:
        found.append(
            "This service connects to the platform database as the account that owns its tables, which can turn "
            "off what keeps the audit log from being changed. Connect as the services' account."
        )
    return found


def main(env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    url = env.get(URL_ENV, "")
    if not url:
        print(f"error: set {URL_ENV} to the address of the account that owns the tables", file=sys.stderr)
        return 1
    engine = create_engine(url, hide_parameters=True)
    try:
        grant(engine, env.get(ACCOUNT_ENV, "").strip() or DEFAULT_ACCOUNT, env.get(PASSWORD_ENV, ""))
    except AccountError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except SQLAlchemyError as e:
        print(f"error: the platform database refused or could not be reached ({type(e).__name__})", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print("The services' account is up to date: it may read and write rows, and owns nothing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
