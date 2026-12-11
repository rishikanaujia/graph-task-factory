"""The production setting: reading it, judging a secret and the data folder, and refusing."""

from __future__ import annotations

from pathlib import Path

import pytest

from graph_task_factory.utils import production
from graph_task_factory.utils.production import UnsafeConfiguration

GOOD = "k3q9-Vx7!mB2@zL5#pR8"


def test_the_environment_is_development_unless_it_says_production_and_a_mistyped_one_is_refused() -> None:
    """Unset is development. "Production" in any case is production. Anything else is refused, so that a
    mistyped production is not quietly development."""
    assert production.environment_of({}) == "development"
    assert production.environment_of({"GTF_ENVIRONMENT": " Production "}) == "production"
    assert production.environment_of({"GTF_ENVIRONMENT": "development"}) == "development"
    with pytest.raises(ValueError, match="must be development or production"):
        production.environment_of({"GTF_ENVIRONMENT": "prod"})


@pytest.mark.parametrize(
    ("secret", "wrong"),
    [
        ("", "is not set"),
        ("short-one", "is shorter than 16 characters"),
        ("aaaaaaaaaaaaaaaaaaaaaaaa", "is a well-known value or is easily guessed"),
        ("postgres", "is shorter than 16 characters"),
        (GOOD, None),
    ],
)
def test_a_secret_is_weak_when_missing_short_or_well_known_and_the_reason_holds_none_of_it(
    secret: str, wrong: str | None
) -> None:
    """What is wrong is said in words that are the same whatever the secret is."""
    assert production.weakness(secret) == wrong
    found = production.secret_finding("The queue's password", secret)
    assert found == ([f"The queue's password {wrong}."] if wrong else [])
    assert not secret or all(secret not in finding for finding in found)


def test_a_well_known_word_is_weak_in_any_case_and_a_password_is_read_from_an_address() -> None:
    """The words are compared without regard to case. An address gives its password decoded, or nothing."""
    assert "administrator" in production.WELL_KNOWN and len("Administrator") < production.MIN_SECRET_LENGTH
    assert production.password_in("redis://:p%40ss@redis:6379/0") == "p@ss"
    assert (
        production.password_in("postgresql+psycopg://gtf:" + GOOD.replace("#", "%23").replace("@", "%40") + "@db/gtf")
        == GOOD
    )
    assert production.password_in("redis://redis:6379/0") == "" and production.password_in("not an address") == ""


def test_the_data_folder_must_be_there_usable_and_closed_to_everyone_else(tmp_path: Path) -> None:
    """Not set; not there; open to every account; closed and usable."""
    assert production.folder_findings(None, "GTF_DATA_DIR", writes=True) == [
        "GTF_DATA_DIR is not set: there is nowhere to keep graphs and tasks."
    ]
    assert production.folder_findings(tmp_path / "gone", "GTF_DATA_DIR", writes=True) == [
        "GTF_DATA_DIR names a folder that is not there."
    ]
    folder = tmp_path / "data"
    folder.mkdir(mode=0o755)
    (found,) = production.folder_findings(folder, "GTF_DATA_DIR", writes=True)
    assert "accounts other than its owner can open" in found and "chmod go-rwx" in found
    folder.chmod(0o700)
    assert production.folder_findings(folder, "GTF_DATA_DIR", writes=True) == []
    folder.chmod(0o500)
    try:
        assert production.folder_findings(folder, "GTF_DATA_DIR", writes=False) == []
        assert production.folder_findings(folder, "GTF_DATA_DIR", writes=True) == [
            "GTF_DATA_DIR names a folder this service cannot write to."
        ]
    finally:
        folder.chmod(0o700)


def test_production_refuses_with_every_finding_at_once_and_development_checks_nothing() -> None:
    """Two findings: both are in the refusal. None: it starts. Development is never refused."""
    production.refuse_if_unsafe("The API", "production", [])
    production.refuse_if_unsafe("The API", "development", ["anything"])
    with pytest.raises(UnsafeConfiguration) as refused:
        production.refuse_if_unsafe("The API", "production", ["First.", "Second."])
    assert refused.value.findings == ["First.", "Second."]
    said = str(refused.value)
    assert (
        said.startswith("The API will not start: GTF_ENVIRONMENT is production") and "  - First.\n  - Second." in said
    )


@pytest.mark.parametrize(
    "secret",
    [
        "aaaaaaaaaaaaaaab",
        "passwordpassword",
        "1234567890123456",
        "gtfgtfgtfgtfgtfgtf",
        "password12345678",
        "Administrator2026",
    ],
)
def test_a_secret_that_is_long_and_still_guessed_at_once_is_weak(secret: str) -> None:
    """Sixteen characters of one letter and another, a word said twice, digits alone, three letters said six
    times, a well-known word with a few characters after it: each passed when only length was looked at."""
    assert production.weakness(secret) == "is a well-known value or is easily guessed"


@pytest.mark.parametrize(
    "secret", [GOOD, "9f8e7d6c5b4a39281706f5e4d3c2b1a0ffeeddcc", "MARKER-db-4f9a2c7e1b", "correct horse battery staple"]
)
def test_a_generated_secret_and_a_long_phrase_are_not_weak(secret: str) -> None:
    """What `openssl rand -hex` gives, and several words together."""
    assert production.weakness(secret) is None


def test_hosts_an_installation_allows_may_not_cover_this_machine_or_most_of_every_address() -> None:
    """An entry allows every port on what it names. Everything, the local addresses, and the installation's
    own services by name are each a finding; a single host, a private network and the machine that runs
    Docker are not."""
    from graph_task_factory.utils.addresses import AllowedHosts

    def found(text: str) -> list[str]:
        return production.allowed_hosts_findings(AllowedHosts.parse(text), "GTF_ALLOWED_DATABASE_HOSTS")

    assert found("") == [] and found("10.2.3.4, db.example.com, host.docker.internal, 10.2.0.0/16, 10.0.0.0/8") == []
    for wide in ("0.0.0.0/0", "::/0", "128.0.0.0/1"):
        (finding,) = found(wide)
        assert "a great part of every address there is" in finding
    for local in ("127.0.0.0/8", "127.0.0.1", "::1"):
        (finding,) = found(local)
        assert "this machine itself" in finding
    assert len(found("db, redis, reader, localhost")) == 4


def test_the_demo_database_allowed_is_a_finding() -> None:
    """The demo database's account has a published password: production refuses an installation that lets
    connections reach it, so the demo cannot be left switched on."""
    from graph_task_factory.utils.addresses import AllowedHosts

    (finding,) = production.allowed_hosts_findings(
        AllowedHosts.parse("db.example.com, demo-db"), "GTF_ALLOWED_DATABASE_HOSTS"
    )
    assert "demo-db" in finding and "made-up database" in finding
    assert production.allowed_hosts_findings(AllowedHosts.parse("demo-db.example.com"), "X") == []


def test_a_data_folder_open_to_a_group_is_refused_as_one_open_to_everyone_is(tmp_path: Path) -> None:
    """Only its owner may open the folder that holds values copied from connected databases."""
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    for mode in (0o770, 0o750, 0o705):
        folder.chmod(mode)
        (found,) = production.folder_findings(folder, "GTF_DATA_DIR", writes=True)
        assert "accounts other than its owner can open" in found
    folder.chmod(0o700)
    assert production.folder_findings(folder, "GTF_DATA_DIR", writes=True) == []


def test_an_address_over_plain_http_at_another_machine_is_a_finding() -> None:
    """A gateway over plain HTTP carries its key and what is sent to models in the clear. One on this machine,
    or a service of the installation named by one word, crosses no network."""
    said = "the key"
    assert production.plain_address_finding("https://gateway.example.com/v1", "X", said) == []
    for here in (
        "http://localhost:4000",
        "http://127.0.0.1:4000",
        "http://host.docker.internal:11434",
        "http://litellm:4000",
    ):
        assert production.plain_address_finding(here, "X", said) == []
    (found,) = production.plain_address_finding("http://gateway.example.com:4000", "X", said)
    assert found == "X is plain HTTP to another machine: the key would cross the network unencrypted."
