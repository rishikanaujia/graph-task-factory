"""The API's description that the frontend's types are generated from."""

from __future__ import annotations

from pathlib import Path

from graph_task_factory.server import openapi

FRONTEND_COPY = Path(__file__).resolve().parents[3] / "frontend" / "openapi.json"


def test_the_frontends_copy_of_the_api_description_is_current() -> None:
    """A route or a response changed without the frontend's copy being made again fails here.

    Make it again with: uv run python -m graph_task_factory.server.openapi > frontend/openapi.json
    and then, in frontend/: npm run api:types
    """
    assert FRONTEND_COPY.read_text() == openapi.text()


def test_the_description_is_made_without_a_database() -> None:
    """Nothing connects: the routes alone describe the API, so it can be generated anywhere."""
    paths = openapi.document()["paths"]
    assert {"/api/me", "/api/auth/sign-in", "/api/auth/sign-out", "/api/health"} <= set(paths)
