"""Which package may import which. Do not weaken this test.

The engine must stay free of the platform so it can run from the command line
alone and be published by itself; the API must never import the engine or the
workers. A package that does not exist yet has nothing to check and passes.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT.name

# package -> the sibling packages it may import. Its own modules are always allowed.
ALLOWED: dict[str, set[str]] = {
    "engine": {"utils"},
    "dal": {"utils"},
    "server": {"dal", "utils"},
    "workers": {"engine", "dal", "utils"},
    "utils": set(),
}


def _imports(path: Path) -> set[str]:
    """Top-level packages of graph_task_factory that a file imports."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                # A relative import stays inside its own package or climbs out of
                # it; climbing out is refused outright, because it hides which
                # package is being reached.
                if node.level > len(path.relative_to(ROOT).parts) - 1:
                    found.add("<relative import out of the package>")
                continue
            names = [node.module or ""]
        for name in names:
            parts = name.split(".")
            if parts[0] == PACKAGE and len(parts) > 1:
                found.add(parts[1])
    return found


@pytest.mark.parametrize("package", sorted(ALLOWED))
def test_package_imports_only_what_it_may(package: str) -> None:
    """Every module of a package imports only its own package and the allowed ones."""
    folder = ROOT / package
    if not folder.is_dir():
        pytest.skip(f"{package} does not exist yet")
    offences = []
    for path in sorted(folder.rglob("*.py")):
        extra = _imports(path) - {package} - ALLOWED[package]
        if extra:
            offences.append(f"{path.relative_to(ROOT)} imports {sorted(extra)}")
    assert not offences, "\n".join(offences)


def test_every_package_has_a_rule() -> None:
    """A new top-level package must be given a rule here before it is used."""
    packages = {p.name for p in ROOT.iterdir() if p.is_dir() and (p / "__init__.py").exists()}
    assert packages - {"tests"} <= set(ALLOWED), f"No import rule for {sorted(packages - set(ALLOWED) - {'tests'})}"


def test_the_check_catches_a_forbidden_import(tmp_path: Path) -> None:
    """The scan itself works: a file importing the server is seen to do so."""
    bad = tmp_path / "bad.py"
    bad.write_text(f"from {PACKAGE}.server import app\nimport {PACKAGE}.dal.models\nimport os\n")
    assert _imports(bad) == {"server", "dal"}


def test_the_ways_of_showing_the_api_knows_are_the_engines_solver_kinds() -> None:
    """The API checks a solver's way of showing by name and never imports the engine: the names are the same."""
    from graph_task_factory.engine.solvers import SolverKind
    from graph_task_factory.utils.solvers import WAYS_OF_SHOWING

    assert tuple(kind.value for kind in SolverKind) == WAYS_OF_SHOWING


def test_the_check_names_the_api_knows_are_the_engines_hard_checks_in_their_order() -> None:
    """The API names the checks an edit is put through and never imports the engine: the list is the same."""
    from graph_task_factory.dal.task_edits import SOLVER_AGREEMENT
    from graph_task_factory.engine.checks import HARD_CHECKS
    from graph_task_factory.utils.checks import HARD_CHECK_NAMES

    assert tuple(name for name, _ in HARD_CHECKS) == HARD_CHECK_NAMES
    assert HARD_CHECK_NAMES[-1] == SOLVER_AGREEMENT
