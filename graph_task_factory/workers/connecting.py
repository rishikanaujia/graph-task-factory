"""From a stored connection to settings the engine can connect with.

Every job that reaches a customer's database starts here: the address is
checked again (it was checked when saved, and names can come to mean other
addresses), and the sealed password is opened. This is the only code that
holds a connection's password in the clear; it hands it to the engine inside
`ConnectionSettings`, which never prints it.
"""

from __future__ import annotations

from graph_task_factory.dal import connection_tests as tests
from graph_task_factory.dal.models import Connection
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.utils.addresses import AddressRefused, Refusal, Resolver, checked_addresses
from graph_task_factory.utils.sealing import SecretError, open_sealed
from graph_task_factory.workers.settings import WorkerSettings

_REFUSALS = {
    Refusal.BAD_ADDRESS: tests.BAD_ADDRESS,
    Refusal.NAME_NOT_FOUND: "name_not_found",  # the engine's word for the same thing
    Refusal.NOT_ALLOWED: tests.ADDRESS_NOT_ALLOWED,
}


class CannotConnect(Exception):
    """A connection that will not be connected to, before anything was sent: why, as one word and a sentence."""

    def __init__(self, outcome: str, detail: str) -> None:
        super().__init__(detail)
        self.outcome, self.detail = outcome, detail


def connection_settings(
    connection: Connection, settings: WorkerSettings, resolve: Resolver | None = None
) -> ConnectionSettings:
    """What the engine needs to connect. Raises `CannotConnect` for a refused address or an unreadable password."""
    try:
        resolver = {"resolve": resolve} if resolve is not None else {}
        addresses = checked_addresses(connection.host, connection.port, settings.allowed_hosts, **resolver)
    except AddressRefused as e:
        raise CannotConnect(_REFUSALS[e.kind], str(e)) from e
    try:
        password = open_sealed(settings.secrets_private_key, str(connection.id), connection.sealed_password)
    except SecretError as e:
        raise CannotConnect(tests.SECRET_UNREADABLE, f"{e}. Enter the connection's password again.") from e
    return ConnectionSettings(
        type=DatabaseType(connection.type),
        # The address that was just checked, not the name: a name could
        # resolve to something else when the driver asked again.
        host=addresses[0],
        port=connection.port,
        database=connection.database,
        schema_name=connection.schema_name,
        user=connection.account,
        password=password,
        encrypted=connection.encrypted,
    )
