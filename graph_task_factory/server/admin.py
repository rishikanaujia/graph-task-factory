"""The admin command: making people and workspaces before there are invitations (slice P7).

    gtf-admin create-user --email a@example.com --name "A Person"
    gtf-admin create-workspace --name Analytics --owner a@example.com
    gtf-admin add-member --workspace <id> --email b@example.com --role editor
    gtf-admin remove-member --workspace <id> --email b@example.com
    gtf-admin disable-user --email b@example.com
    gtf-admin list
    gtf-admin set-price --provider litellm --model <name> --sent 2.50 --received 10
    gtf-admin prices
    gtf-admin set-ceiling --workspace <id> --amount 5      (or --none)
    gtf-admin make-demo --owner a@example.com [--limit 1] [--demo-db]
    gtf-admin check-config
    gtf-admin new-secret-key

It is run by whoever runs the installation, on the machine that can reach the
platform database (GTF_DATABASE_URL). A password is asked for, or read from
standard input when that is not a terminal; it is never an argument, which
would leave it in the shell's history and the process list. Every change is
written to the audit log as made by the admin command.

`set-price` says what a provider's model costs from now on, for a million
tokens sent and a million received (docs/product/R6.md). Prices are the
installation's: workspaces see them and cannot change them. A price of 0 says
a model costs nothing; a model with no price has a cost that is not known.

`set-ceiling` says the most a workspace's owner may set its monthly limit to,
and keeps the limit under it; with `--none` the owner decides alone again
(docs/product/R15.md). A workspace made by signing up starts with one.

`make-demo` makes the account "Try the demo" signs in as (`GTF_DEMO_ACCOUNT`),
with a random password it does not print, a workspace "Demo" owned by
`--owner`, the demo account as its editor, and a ceiling and limit of
`--limit`. With `--demo-db` it adds the connection to the demo database of
Docker Compose's demo profile.

`check-config` prints everything in the API's configuration that production
would refuse (docs/product/R7.md), and exits 1 if there is anything. The
workers and the reader have their own: `python -m graph_task_factory.workers.check`.

`new-secret-key` needs no database. It makes the pair of keys that connection
passwords are sealed and opened with, and prints them once, as the two settings
to put in the installation's environment: the public one for the API, the
private one for the worker and nowhere else. They are kept nowhere by this
command.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as Db

from graph_task_factory.dal import accounts, cost
from graph_task_factory.dal.db import DatabaseNotConfigured, make_engine, make_session_factory
from graph_task_factory.dal.models import Membership, User, Workspace
from graph_task_factory.server import audit, demo, people, production
from graph_task_factory.server.access import Role
from graph_task_factory.server.errors import ApiError
from graph_task_factory.server.identity import now
from graph_task_factory.server.settings import Settings, SettingsError
from graph_task_factory.utils import sealing

EXIT_OK, EXIT_FAILED = 0, 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gtf-admin", description="Manage people and workspaces.")
    commands = parser.add_subparsers(dest="command", required=True)
    user = commands.add_parser("create-user", help="Make an account. The password is asked for.")
    user.add_argument("--email", required=True)
    user.add_argument("--name", default="")
    workspace = commands.add_parser("create-workspace", help="Make a workspace with its first owner.")
    workspace.add_argument("--name", required=True)
    workspace.add_argument("--owner", required=True, help="The owner's email address")
    add = commands.add_parser("add-member", help="Add a person to a workspace, or change their role.")
    add.add_argument("--workspace", required=True, type=uuid.UUID)
    add.add_argument("--email", required=True)
    add.add_argument("--role", required=True, choices=[r.value for r in Role])
    remove = commands.add_parser("remove-member", help="Take a person out of a workspace.")
    remove.add_argument("--workspace", required=True, type=uuid.UUID)
    remove.add_argument("--email", required=True)
    disable = commands.add_parser("disable-user", help="Stop a person signing in and end their sessions.")
    disable.add_argument("--email", required=True)
    reset = commands.add_parser(
        "set-password", help="Give a person a new password and end their sessions. The password is asked for."
    )
    reset.add_argument("--email", required=True)
    commands.add_parser("list", help="List workspaces and their members.")
    price = commands.add_parser(
        "set-price", help="Say what a provider's model costs from now on, for a million tokens each way."
    )
    price.add_argument("--provider", required=True)
    price.add_argument("--model", required=True)
    price.add_argument("--sent", required=True, help="The amount for a million tokens sent to the model")
    price.add_argument("--received", required=True, help="The amount for a million tokens received from it")
    commands.add_parser("prices", help="List the price in force for each model that has one.")
    ceiling = commands.add_parser(
        "set-ceiling", help="Say the most a workspace's owner may set its monthly limit to, or remove that."
    )
    ceiling.add_argument("--workspace", required=True, type=uuid.UUID)
    which = ceiling.add_mutually_exclusive_group(required=True)
    which.add_argument("--amount", help="The ceiling, in the installation's currency")
    which.add_argument("--none", action="store_true", help="No ceiling: the owner decides the limit alone")
    make_demo = commands.add_parser(
        "make-demo", help="Make the demo account, its workspace and its ceiling (GTF_DEMO_ACCOUNT names it)."
    )
    make_demo.add_argument("--owner", required=True, help="The email address of the workspace's owner")
    make_demo.add_argument("--limit", default="1", help="The workspace's monthly limit and ceiling")
    make_demo.add_argument("--demo-db", action="store_true", help="Add the connection to the demo database")
    commands.add_parser("check-config", help="Say what would stop the API starting in production, without starting it.")
    commands.add_parser(
        "new-secret-key", help="Make the pair of keys that passwords of connections are sealed and opened with."
    )
    return parser


def _read_password() -> str:
    if sys.stdin.isatty():
        first = getpass.getpass("Password: ")
        if first != getpass.getpass("Again: "):
            raise people.PeopleError("The two passwords differ")
        return first
    return sys.stdin.readline().rstrip("\n")


def run(db: Db, settings: Settings, args: argparse.Namespace, password: str | None = None) -> str:
    """Carry out one command and commit. Returns what to tell the person. Raises `PeopleError` when refused."""
    at = now()
    if args.command == "create-user":
        secret = password if password is not None else _read_password()
        user = people.create_user(
            db, email=args.email, name=args.name, password=secret, min_length=settings.password_min_length, at=at
        )
        message = f"Made an account for {user.email}."
    elif args.command == "create-workspace":
        made = people.create_workspace(db, name=args.name, owner_email=args.owner, at=at)
        message = f"Made workspace {made.name!r} with id {made.id}."
    elif args.command == "add-member":
        member = people.set_member(db, workspace_id=args.workspace, email=args.email, role=Role(args.role), at=at)
        message = f"{people.normalise_email(args.email)} is now {member.role} of that workspace."
    elif args.command == "remove-member":
        people.remove_member(db, workspace_id=args.workspace, email=args.email, at=at)
        message = f"{people.normalise_email(args.email)} is no longer a member of that workspace."
    elif args.command == "set-password":
        secret = password if password is not None else _read_password()
        user = people.set_password(
            db, email=args.email, password=secret, min_length=settings.password_min_length, at=at
        )
        message = f"{user.email} has a new password, and their sessions are ended."
    elif args.command == "set-price":
        try:
            price = cost.set_price(db, args.provider, args.model, args.sent, args.received, audit.ADMIN_COMMAND, at)
        except cost.CostError as e:
            raise people.PeopleError(str(e)) from e
        audit.record(
            db,
            at=at,
            actor=None,
            action="price.set",
            target=f"{price.provider} {price.model}",
            details={"sent": str(price.sent), "received": str(price.received), "currency": settings.currency},
        )
        message = (
            f"From now on {price.provider} {price.model} costs {cost.said(price.sent)} {settings.currency} for a "
            f"million tokens sent and {cost.said(price.received)} {settings.currency} for a million received. "
            "Work already recorded keeps the price it was costed at."
        )
    elif args.command == "prices":
        held = cost.prices(db, at)
        lines = [
            f"{p.provider} {p.model}: {cost.said(p.sent)} sent, {cost.said(p.received)} received "
            f"({settings.currency} for a million tokens), since {p.from_at:%Y-%m-%d %H:%M} UTC"
            for p in held
        ]
        message = "\n".join(lines) or "No price is set. Until one is, what a model's work cost is not known."
    elif args.command == "set-ceiling":
        if db.get(Workspace, args.workspace) is None:
            raise people.PeopleError(f"No workspace {args.workspace}")
        demo.set_ceiling(db, settings, args.workspace, None if args.none else args.amount, at=at)
        held = cost.ceiling_of(db, args.workspace)
        limit = cost.limit_of(db, args.workspace)
        message = (
            "That workspace has no ceiling: its owner sets the limit."
            if held is None
            else f"That workspace's limit can be at most {cost.said(held)} {settings.currency}; "
            f"it is {cost.said(limit) if limit is not None else 'not set'}."
        )
    elif args.command == "make-demo":
        try:
            user, workspace = demo.make(
                db, settings, owner_email=args.owner, limit=args.limit, demo_db=args.demo_db, at=at
            )
        except ApiError as e:
            raise people.PeopleError(e.message.rstrip(".")) from e
        message = (
            f"Made the demo account {user.email} and workspace {workspace.name!r} with id {workspace.id}. "
            'Its password is not shown to anyone: "Try the demo" signs in to it.'
        )
    elif args.command == "disable-user":
        user = people.disable_user(db, email=args.email, at=at)
        message = f"{user.email} can no longer sign in, and their sessions are ended."
    else:
        lines = []
        for workspace in db.scalars(select(Workspace).order_by(Workspace.name, Workspace.id)):
            lines.append(f"{workspace.id}  {workspace.name}")
            members = db.execute(
                select(User.email, Membership.role, User.disabled)
                .join(Membership, Membership.user_id == User.id)
                .where(Membership.workspace_id == workspace.id)
                .order_by(User.email)
            )
            lines += [f"    {role:<7} {email}{' (disabled)' if off else ''}" for email, role, off in members]
        message = "\n".join(lines) or "No workspaces."
    db.commit()
    return message


def new_secret_key() -> str:
    """The two settings for a new pair of keys, with where each goes."""
    public, private = sealing.new_key_pair()
    return (
        "# For the API and the worker. Not a secret: it can only seal.\n"
        f"{sealing.PUBLIC_KEY_ENV}={public}\n"
        "# For the worker only. Whoever has it can read every stored password. Keep a copy somewhere safe:\n"
        "# without it, every connection's password has to be entered again.\n"
        f"{sealing.PRIVATE_KEY_ENV}={private}"
    )


def check_config(env: Mapping[str, str]) -> int:
    """Print everything that would stop the API starting in production, whatever GTF_ENVIRONMENT is. Exits 1
    when anything is found. No finding holds a secret's value."""
    try:
        settings = Settings.from_env(env)
    except SettingsError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_FAILED
    found = production.findings(settings)
    if settings.database_url:
        engine = make_engine(settings.database_url)
        try:
            sessions = make_session_factory(engine)
            found += production.database_findings(sessions) + accounts.findings(sessions)
        finally:
            engine.dispose()
    if not found:
        print("Nothing unsafe was found in the API's configuration.")
        return EXIT_OK
    print("The API would not start in production:")
    for finding in found:
        print(f"  - {finding}")
    return EXIT_FAILED


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "new-secret-key":
        print(new_secret_key())
        return EXIT_OK
    if args.command == "check-config":
        return check_config(os.environ)
    try:
        settings = Settings.from_env(os.environ)
        engine = make_engine(settings.database_url)
    except (SettingsError, DatabaseNotConfigured) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_FAILED
    try:
        with make_session_factory(engine)() as db:
            print(run(db, settings, args))
    except people.PeopleError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_FAILED
    except SQLAlchemyError as e:
        # The driver's text can repeat the database's address, which holds its password.
        print(f"error: the database refused or could not be reached ({type(e).__name__})", file=sys.stderr)
        return EXIT_FAILED
    finally:
        engine.dispose()
    return EXIT_OK
