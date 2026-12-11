"""The production setting, and what makes a configuration unsafe (docs/product/R7.md).

`GTF_ENVIRONMENT` is `development` (when unset) or `production`. With
`production`, each service looks at its own configuration when it starts and
refuses to start if any of it is unsafe, saying every reason at once.

This module holds what the services share: reading the setting, judging a
secret, judging the folder that customer data is kept in, and the refusal
itself. Which settings each service looks at is in `server/production.py` and
`workers/production.py`.

**No finding ever holds a secret's value,** or any part of one: a finding
names the setting and says what is wrong with it.
"""

from __future__ import annotations

import ipaddress
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import unquote, urlsplit

# Addresses that are this machine, whatever name it is reached by.
_THIS_MACHINE = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))

ENVIRONMENT_ENV = "GTF_ENVIRONMENT"
DEVELOPMENT, PRODUCTION = "development", "production"

# The shortest secret taken in production. A guess at "not typed from memory": a generated
# one is far longer (`openssl rand -hex 32` is 64 characters).
MIN_SECRET_LENGTH = 16
# Values that are a password in name only. Compared without regard to case.
WELL_KNOWN = frozenset(
    {
        "password",
        "passw0rd",
        "postgres",
        "postgresql",
        "redis",
        "secret",
        "changeme",
        "change-me",
        "change_me",
        "admin",
        "administrator",
        "default",
        "example",
        "gtf",
        "token",
        "letmein",
    }
)

DEVELOPMENT_NOTICE = (
    f"{ENVIRONMENT_ENV} is {DEVELOPMENT}: the configuration is not checked. "
    f"Set it to {PRODUCTION} for an installation other people use."
)


class UnsafeConfiguration(Exception):
    """A production service was asked to start on a configuration that is unsafe. `findings` says each reason."""

    def __init__(self, service: str, findings: list[str]) -> None:
        self.service, self.findings = service, list(findings)
        listed = "\n".join(f"  - {finding}" for finding in self.findings)
        super().__init__(
            f"{service} will not start: {ENVIRONMENT_ENV} is {PRODUCTION} and its configuration is unsafe.\n{listed}"
        )


def environment_of(env: Mapping[str, str]) -> str:
    """The environment the settings name: development when unset. Raises `ValueError` for anything else, so
    that a mistyped "production" is not taken for development."""
    named = env.get(ENVIRONMENT_ENV, "").strip().lower() or DEVELOPMENT
    if named not in (DEVELOPMENT, PRODUCTION):
        raise ValueError(f"{ENVIRONMENT_ENV} must be {DEVELOPMENT} or {PRODUCTION}")
    return named


def weakness(secret: str) -> str | None:
    """What is wrong with a secret, in words that hold nothing of it; None when nothing is."""
    if not secret:
        return "is not set"
    if len(secret) < MIN_SECRET_LENGTH:
        return f"is shorter than {MIN_SECRET_LENGTH} characters"
    if secret.lower() in WELL_KNOWN or _guessable(secret):
        return "is a well-known value or is easily guessed"
    return None


# The fewest different characters a secret may be made of. A guess: a generated one of 16 characters or
# more has far more; "passwordpassword" has seven.
MIN_DIFFERENT_CHARACTERS = 8


def _guessable(secret: str) -> bool:
    """Long enough and still no secret: few different characters, digits alone, one piece said again and
    again, or a well-known word with something on the end."""
    lowered = secret.lower()
    if len(set(lowered)) < MIN_DIFFERENT_CHARACTERS or lowered.isdigit():
        return True
    if any(lowered == lowered[:size] * (len(lowered) // size) for size in range(1, len(lowered) // 2 + 1)):
        return True
    return any(len(word) >= 5 and word in lowered and len(lowered) - len(word) < 10 for word in WELL_KNOWN)


def secret_finding(what: str, secret: str) -> list[str]:
    """A finding for a secret that is too weak, as a list of none or one. `what` names it and its setting."""
    wrong = weakness(secret)
    return [f"{what} {wrong}."] if wrong else []


def password_in(url: str) -> str:
    """The password an address carries, or "" when it has none or is not an address."""
    try:
        return unquote(urlsplit(url).password or "")
    except ValueError:
        return ""


def folder_findings(path: Path | None, setting: str, *, writes: bool) -> list[str]:
    """What is wrong with the folder that graphs and tasks are kept in: customer data.

    It must be there, this service must be able to read it (and write it, if it
    writes), and nobody else on the machine may read it. That the disk under it
    is encrypted cannot be seen from here.
    """
    if path is None:
        return [f"{setting} is not set: there is nowhere to keep graphs and tasks."]
    if not path.is_dir():
        return [f"{setting} names a folder that is not there."]
    found = []
    needed = os.R_OK | os.X_OK | (os.W_OK if writes else 0)
    if not os.access(path, needed):
        found.append(f"{setting} names a folder this service cannot {'write to' if writes else 'read'}.")
    if stat.S_IMODE(path.stat().st_mode) & (stat.S_IRWXG | stat.S_IRWXO):
        found.append(
            f"{setting} names a folder that accounts other than its owner can open. It holds values copied "
            "from connected databases: leave it to its owner alone (chmod go-rwx)."
        )
    return found


def refuse_if_unsafe(service: str, environment: str, findings: list[str]) -> None:
    """Raise `UnsafeConfiguration` when this is production and anything was found. Development is not checked."""
    if environment == PRODUCTION and findings:
        raise UnsafeConfiguration(service, findings)


# The host of the demo database that Docker Compose starts with `--profile demo` (docs/product/R12.md).
DEMO_DATABASE_HOST = "demo-db"


def allowed_hosts_findings(allowed: object, setting: str) -> list[str]:
    """What is unsafe in the hosts an installation lets connections name.

    An entry allows every port on what it names. One that covers this machine
    itself, or a great part of every address there is, lets a person who may
    add a connection point one at the platform's own database, its queue or
    its reader. `allowed` is the parsed setting (`utils.addresses.AllowedHosts`).
    """
    found = []
    for network in getattr(allowed, "networks", ()):
        widest = 8 if network.version == 4 else 32
        if network.prefixlen < widest:
            found.append(
                f"{setting} names {network}, which is a great part of every address there is. Name the single "
                "hosts that databases are on."
            )
        elif network.is_loopback or any(
            network.overlaps(own) for own in _THIS_MACHINE if own.version == network.version
        ):
            found.append(
                f"{setting} names {network}, which is this machine itself: a connection could be pointed at the "
                "platform's own database, queue or reader."
            )
    for name in sorted(getattr(allowed, "names", ())):
        if name in ("localhost", "db", "redis", "reader", "api", "web"):
            found.append(f"{setting} names {name}, which is this installation itself and not a database to connect.")
        elif name == DEMO_DATABASE_HOST:
            found.append(
                f"{setting} names {name}, the made-up database for trying the product (deploy/setup.sh --demo). "
                "Its read-only account's password is published; it has no place in an installation other people use."
            )
    return found


def plain_address_finding(url: str, setting: str, what: str, plain: str = "http") -> list[str]:
    """A finding for an address reached without TLS (`plain`: http, or redis) at another machine. One on this
    machine, or a service of this installation named by a single word, is not sent across a network."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return [f"{setting} is not an address."]
    host = (parts.hostname or "").lower()
    here = host in ("localhost", "127.0.0.1", "::1", "host.docker.internal") or (host and "." not in host)
    if parts.scheme == plain and not here:
        said = "plain HTTP" if plain == "http" else f"{plain}:// without TLS"
        return [f"{setting} is {said} to another machine: {what} would cross the network unencrypted."]
    return []
