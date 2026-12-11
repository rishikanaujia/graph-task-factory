"""Which database addresses are connected to: never, only when named, or always."""

from __future__ import annotations

import pytest

from graph_task_factory.utils.addresses import AddressRefused, AllowedHosts, Refusal, checked_addresses

NOBODY = AllowedHosts()
NAMES = {
    "db.example.com": ["93.184.216.34"],
    "both.example.com": ["2606:2800:220:1:248:1893:25c8:1946", "93.184.216.34"],
    "internal.example.com": ["10.1.2.3"],
    "mixed.example.com": ["93.184.216.34", "10.1.2.3"],
    "metadata.example.com": ["169.254.169.254"],
    "scoped.example.com": ["fe80::1%en0"],
}


def resolve(host: str, _port: int) -> list[str]:
    # Names are looked up without regard to case, as DNS does.
    if host.lower() not in NAMES:
        raise OSError("no such name")
    return NAMES[host.lower()]


def test_a_public_address_and_a_name_that_resolves_to_one_are_allowed() -> None:
    """What comes back is the addresses to connect to, IPv4 first."""
    assert checked_addresses("93.184.216.34", 5432, NOBODY, resolve) == ("93.184.216.34",)
    assert checked_addresses(" db.example.com ", 3306, NOBODY, resolve) == ("93.184.216.34",)
    assert checked_addresses("both.example.com", 3306, NOBODY, resolve) == (
        "93.184.216.34",
        "2606:2800:220:1:248:1893:25c8:1946",
    )


@pytest.mark.parametrize(
    "host",
    [
        "169.254.169.254",  # the cloud providers' metadata service
        "fe80::1",
        "224.0.0.1",
        "0.0.0.0",  # noqa: S104  (an address to refuse, not one to listen on)
        "::",
        "240.0.0.1",
        "::ffff:169.254.169.254",  # the metadata service written as an IPv6 address
        "metadata.example.com",
        "scoped.example.com",
    ],
)
def test_some_addresses_are_never_connected_to_even_when_named(host: str) -> None:
    """Link-local, multicast, unspecified and reserved addresses are refused whatever the installation allows."""
    everything = AllowedHosts.parse("0.0.0.0/0, ::/0, metadata.example.com, scoped.example.com")
    with pytest.raises(AddressRefused, match="never connects") as raised:
        checked_addresses(host, 5432, everything, resolve)
    assert raised.value.kind is Refusal.NOT_ALLOWED


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "::1", "10.1.2.3", "172.16.0.9", "192.168.1.5", "100.64.0.1", "fd00::5", "::ffff:10.1.2.3"],
)
def test_private_and_loopback_addresses_are_refused_until_the_installation_names_them(host: str) -> None:
    """Refused by default, with the setting to change named; allowed once a network that holds them is listed."""
    with pytest.raises(AddressRefused, match="GTF_ALLOWED_DATABASE_HOSTS") as raised:
        checked_addresses(host, 5432, NOBODY, resolve)
    assert raised.value.kind is Refusal.NOT_ALLOWED
    allowed = AllowedHosts.parse("127.0.0.0/8, ::1, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, fd00::/8")
    assert len(checked_addresses(host, 5432, allowed, resolve)) == 1


def test_a_name_is_refused_when_any_address_it_resolves_to_is() -> None:
    """One public and one private address: refused, so the private one cannot be reached behind the public one."""
    with pytest.raises(AddressRefused, match="private network"):
        checked_addresses("mixed.example.com", 5432, NOBODY, resolve)
    with pytest.raises(AddressRefused):
        checked_addresses("internal.example.com", 5432, NOBODY, resolve)


def test_a_private_host_can_be_allowed_by_name_or_by_network() -> None:
    """Naming the host allows whatever it resolves to; naming a network allows any host in it. Names ignore case."""
    assert checked_addresses("Internal.Example.com", 5432, AllowedHosts.parse("internal.example.com"), resolve) == (
        "10.1.2.3",
    )
    assert checked_addresses("internal.example.com", 5432, AllowedHosts.parse("10.1.0.0/16"), resolve) == ("10.1.2.3",)
    with pytest.raises(AddressRefused):
        checked_addresses("internal.example.com", 5432, AllowedHosts.parse("10.2.0.0/16, other.example.com"), resolve)


def test_a_name_with_no_address_is_its_own_refusal() -> None:
    """A name that does not resolve is "not found", not "not allowed"."""
    with pytest.raises(AddressRefused, match="No address was found") as raised:
        checked_addresses("nowhere.example.com", 5432, NOBODY, resolve)
    assert raised.value.kind is Refusal.NAME_NOT_FOUND


@pytest.mark.parametrize("port", [None, 0, 22, 80, 443, 1023, 65536, -1])
def test_a_port_outside_the_range_is_refused(port: int | None) -> None:
    """Ports an operating system keeps for its own services are not database ports."""
    with pytest.raises(AddressRefused, match="port") as raised:
        checked_addresses("93.184.216.34", port, NOBODY, resolve)
    assert raised.value.kind is Refusal.BAD_ADDRESS


@pytest.mark.parametrize(
    "host",
    [
        "",
        "   ",
        "db example.com",
        "db.example.com/x",
        "user@db.example.com",
        "db.example.com:5432",
        "-db.com",
        "a" * 300,
    ],
)
def test_what_is_not_a_host_is_refused_before_anything_is_resolved(host: str) -> None:
    """Only a host name or an IP address is looked up; anything else is refused without a lookup."""

    def never(_host: str, _port: int) -> list[str]:
        raise AssertionError("looked up")

    with pytest.raises(AddressRefused, match="host name or an IP address") as raised:
        checked_addresses(host, 5432, NOBODY, never)
    assert raised.value.kind is Refusal.BAD_ADDRESS


def test_the_list_of_allowed_hosts_is_read_and_a_bad_entry_is_named() -> None:
    """Names, addresses and networks, separated by commas; an entry that is none of them is an error that names it."""
    allowed = AllowedHosts.parse(" Host.Docker.Internal , 10.0.0.0/8,192.168.1.7,, ")
    assert allowed.names == {"host.docker.internal"} and len(allowed.networks) == 2
    assert AllowedHosts.parse("") == AllowedHosts()
    for bad in ("10.0.0.0/40", "db example", "http://db"):
        with pytest.raises(ValueError, match="GTF_ALLOWED_DATABASE_HOSTS"):
            AllowedHosts.parse(bad)


@pytest.mark.parametrize("address", ["fd00:ec2::254", "168.63.129.16", "100.100.100.200", "192.0.0.192"])
def test_a_cloud_providers_metadata_address_is_refused_whatever_the_installation_allows(address: str) -> None:
    """Four that are not link-local, one of them a public address: refused by itself, when it is allowed by
    name, by its network or by everything, and when an allowed name resolves to it."""
    for allowed in ("", address, "0.0.0.0/0, ::/0", "fd00::/8, 100.64.0.0/10", "meta.example.com"):
        with pytest.raises(AddressRefused, match="never connects to") as refused:
            checked_addresses(address, 5432, AllowedHosts.parse(allowed), resolve)
        assert refused.value.kind is Refusal.NOT_ALLOWED
    with pytest.raises(AddressRefused, match="never connects to"):
        checked_addresses("meta.example.com", 5432, AllowedHosts.parse("meta.example.com"), lambda _h, _p: [address])


def test_site_local_ipv6_is_private_though_python_calls_it_global() -> None:
    """fec0::/10 was withdrawn and is still private where it is used: refused until the installation allows it."""
    with pytest.raises(AddressRefused, match="private network"):
        checked_addresses("fec0::1", 5432, AllowedHosts.parse(""), resolve)
    assert checked_addresses("fec0::1", 5432, AllowedHosts.parse("fec0::/10"), resolve) == ("fec0::1",)
