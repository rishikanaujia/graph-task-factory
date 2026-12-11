"""`deploy/setup.sh`, which makes deploy/.env for trying the product (docs/product/R12.md).

Run on a copy of the script and of deploy/.env.example in a folder of the test's own, with the commands that
build the image and make the key pair replaced: no Docker is needed.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
SECRETS = ("GTF_PLATFORM_DB_PASSWORD", "GTF_APP_DB_PASSWORD", "GTF_REDIS_PASSWORD", "GTF_READER_TOKEN")
# Stand-ins for the key pair, recognisable wherever they turn up.
PUBLIC, PRIVATE = "public-key-marker-1f2e", "private-key-marker-9a8b"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("openssl") is None, reason="needs bash and openssl"
)


def _folder(tmp_path: Path) -> Path:
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    shutil.copy(DEPLOY / "setup.sh", deploy / "setup.sh")
    shutil.copy(DEPLOY / ".env.example", deploy / ".env.example")
    return deploy


def _run(deploy: Path, *args: str, keys: str | None = None) -> subprocess.CompletedProcess[str]:
    if keys is None:
        keys = f"GTF_SECRETS_PUBLIC_KEY={PUBLIC}\\nGTF_SECRETS_PRIVATE_KEY={PRIVATE}\\n"
    env = {
        **os.environ,
        "GTF_SETUP_BUILD_COMMAND": "true",
        "GTF_SETUP_KEYS_COMMAND": f"printf {keys}",
    }
    bash = shutil.which("bash")
    assert bash
    # The script under test, from this repository, with arguments the test chose.
    return subprocess.run(  # noqa: S603
        [bash, str(deploy / "setup.sh"), *args], env=env, capture_output=True, text=True, timeout=60
    )


def _settings(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if line and not line.startswith("#"))


def test_it_fills_every_secret_and_prints_none_of_them(tmp_path: Path) -> None:
    """Each secret is new and long, the key pair is what the application made, the file is the owner's alone,
    and nothing the script says holds any of them."""
    deploy = _folder(tmp_path)
    done = _run(deploy)
    assert done.returncode == 0, done.stderr
    env_file = deploy / ".env"
    settings = _settings(env_file)
    for name in SECRETS:
        assert re.fullmatch(r"[0-9a-f]{48}", settings[name]), name
    assert len({settings[name] for name in SECRETS}) == len(SECRETS)
    assert (settings["GTF_SECRETS_PUBLIC_KEY"], settings["GTF_SECRETS_PRIVATE_KEY"]) == (PUBLIC, PRIVATE)
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    said = done.stdout + done.stderr
    for value in [settings[name] for name in SECRETS] + [PUBLIC, PRIVATE]:
        assert value not in said
    assert "GTF_READER_TOKEN" in said
    # Without --demo, the demo is not switched on.
    assert settings["GTF_DEMO_DB_PASSWORD"] == "" and settings["GTF_ALLOWED_DATABASE_HOSTS"] == ""
    # Every other line is the example's, as it was.
    example = (deploy / ".env.example").read_text().splitlines()
    written = env_file.read_text().splitlines()
    assert len(written) == len(example)
    changed = [a for a, b in zip(example, written, strict=True) if a != b]
    assert {line.rstrip("=") for line in changed} == {*SECRETS, "GTF_SECRETS_PUBLIC_KEY", "GTF_SECRETS_PRIVATE_KEY"}


def test_with_demo_it_allows_the_demo_database_and_gives_it_a_password(tmp_path: Path) -> None:
    """--demo adds the demo database's host to the allowed ones and writes its own password, unprinted."""
    deploy = _folder(tmp_path)
    done = _run(deploy, "--demo")
    assert done.returncode == 0, done.stderr
    settings = _settings(deploy / ".env")
    assert settings["GTF_ALLOWED_DATABASE_HOSTS"] == "demo-db"
    assert settings["GTF_DEMO_ACCOUNT"] == "demo@example.com"
    assert re.fullmatch(r"[0-9a-f]{48}", settings["GTF_DEMO_DB_PASSWORD"])
    assert settings["GTF_DEMO_DB_PASSWORD"] not in done.stdout + done.stderr
    assert "--profile demo" in done.stdout


def test_it_never_replaces_settings_that_exist(tmp_path: Path) -> None:
    """A deploy/.env that exists holds the installation's secrets: the script refuses and leaves it as it is."""
    deploy = _folder(tmp_path)
    (deploy / ".env").write_text("GTF_REDIS_PASSWORD=kept\n")
    done = _run(deploy, "--demo")
    assert done.returncode == 1
    assert "exists" in done.stderr
    assert (deploy / ".env").read_text() == "GTF_REDIS_PASSWORD=kept\n"


def test_a_key_pair_that_could_not_be_made_leaves_no_file(tmp_path: Path) -> None:
    """Half-made settings would be taken for good ones: if the key pair cannot be made, the file is removed."""
    deploy = _folder(tmp_path)
    done = _run(deploy, keys="nothing\\n")
    assert done.returncode == 1
    assert "key pair could not be made" in done.stderr
    assert not (deploy / ".env").exists()
