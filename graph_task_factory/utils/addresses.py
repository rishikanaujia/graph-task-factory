"""Which database addresses the product will connect to (SEC-3).

A host and a port typed by a user are untrusted. Left unchecked, "test this
connection" would make the product connect to anything its own machine can
reach, the installation's own database and a cloud provider's metadata service
included, and report what answered.

The rules, applied when an address is saved and again just before it is used:

- never: link-local addresses (which include the metadata service), multicast,
  the unspecified address and reserved ranges;
- only when the installation names them: loopback, private ranges and anything
  else that is not a public address;
- everything public: allowed.

A name is resolved and every address it resolves to must pass. The caller then
connects to an address returned here, not to the name again, so a name cannot
answer differently the second time.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

ALLOWED_HOSTS_ENV = "GTF_ALLOWED_DATABASE_HOSTS"

# Database servers listen above the ports an operating system keeps for its own
# services; nothing a person should connect this product to is below.
MIN_PORT, MAX_PORT = 1024, 65535
_HOST_NAME = re.compile(
    r"(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?)(\.[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?)*\.?"
)

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
Resolver = Callable[[str, int], list[str]]


class Refusal(StrEnum):
    BAD_ADDRESS = "bad_address"
    NAME_NOT_FOUND = "name_not_found"
    NOT_ALLOWED = "address_not_allowed"


class AddressRefused(Exception):
    """An address will not be connected to. The message is written for the person who typed it."""

    def __init__(self, message: str, kind: Refusal) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class AllowedHosts:
    """The hosts and networks an installation has said its databases are on."""

    names: frozenset[str] = frozenset()
    networks: tuple[IpNetwork, ...] = ()

    @classmethod
    def parse(cls, text: str) -> AllowedHosts:
        """From a comma-separated list of host names, addresses and networks such as `10.2.0.0/16`.

        Raises `ValueError` naming an entry that is none of those.
        """
        names, networks = set(), []
        for entry in (e.strip().lower() for e in text.split(",")):
            if not entry:
                continue
            try:
                networks.append(ipaddress.ip_network(entry, strict=False))
            except ValueError:
                if "/" in entry or not _HOST_NAME.fullmatch(entry):
                    raise ValueError(
                        f"{ALLOWED_HOSTS_ENV}: {entry!r} is not a host name, an address or a network"
                    ) from None
                names.add(entry.rstrip("."))
        return cls(frozenset(names), tuple(networks))

    def names_host(self, host: str) -> bool:
        return host.lower().rstrip(".") in self.names

    def holds(self, address: IpAddress) -> bool:
        return any(address.version == n.version and address in n for n in self.networks)


def _system_resolver(host: str, port: int) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


# Where cloud providers answer questions about the machine itself, credentials among them, at an address
# that is not link-local: Amazon's over IPv6, Azure's, Alibaba's, Oracle's. Refused whatever is allowed.
_METADATA = frozenset(
    ipaddress.ip_address(a) for a in ("fd00:ec2::254", "168.63.129.16", "100.100.100.200", "192.0.0.192")
)
# Site-local IPv6: withdrawn long ago and called global by Python, yet private wherever it is still used.
_SITE_LOCAL = ipaddress.ip_network("fec0::/10")


def _never(address: IpAddress) -> bool:
    if address in _METADATA:
        return True
    # ::1 is in a range Python calls reserved; loopback is judged with the private addresses, not here.
    if address.is_loopback:
        return False
    return address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved


def _private(address: IpAddress) -> bool:
    return not address.is_global or (address.version == 6 and address in _SITE_LOCAL)


def checked_addresses(
    host: str, port: int | None, allowed: AllowedHosts, resolve: Resolver = _system_resolver
) -> tuple[str, ...]:
    """The addresses `host` stands for, every one of them allowed. Raises `AddressRefused` otherwise.

    `resolve` is replaced in tests; it returns the addresses a name resolves to.
    """
    host = host.strip()
    if port is None or not MIN_PORT <= port <= MAX_PORT:
        raise AddressRefused(f"The port must be a number from {MIN_PORT:,} to {MAX_PORT:,}", Refusal.BAD_ADDRESS)
    try:
        literal: IpAddress | None = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is None and not _HOST_NAME.fullmatch(host.lower()):
        raise AddressRefused("The host must be a host name or an IP address", Refusal.BAD_ADDRESS)

    if literal is not None:
        found = [literal]
    else:
        try:
            found = [ipaddress.ip_address(a.split("%")[0]) for a in resolve(host, port)]
        except (OSError, ValueError) as e:
            raise AddressRefused(f"No address was found for the host name {host}", Refusal.NAME_NOT_FOUND) from e
        if not found:
            raise AddressRefused(f"No address was found for the host name {host}", Refusal.NAME_NOT_FOUND)

    named = allowed.names_host(host)
    checked: list[IpAddress] = []
    for address in found:
        # ::ffff:10.0.0.1 is 10.0.0.1 written another way, and is judged as that.
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if _never(address):
            raise AddressRefused(
                f"{host} is an address this product never connects to (link-local, multicast or reserved)",
                Refusal.NOT_ALLOWED,
            )
        if _private(address) and not named and not allowed.holds(address):
            raise AddressRefused(
                f"{host} is on a private network or on this machine. The person who runs this installation "
                f"can allow it by adding it to {ALLOWED_HOSTS_ENV}",
                Refusal.NOT_ALLOWED,
            )
        if address not in checked:
            checked.append(address)
    # IPv4 first: where a name has both, it is the one more likely to be routed.
    return tuple(str(a) for a in sorted(checked, key=lambda a: (a.version, int(a))))
