"""Print the API's description (OpenAPI) as JSON, for generating the frontend's types.

    uv run python -m graph_task_factory.server.openapi > frontend/openapi.json

The frontend's types are generated from that file, and a test fails when the
file no longer matches the API, so the two cannot drift apart unnoticed. No
database is needed: the description is made from the routes alone.
"""

from __future__ import annotations

import json

from graph_task_factory.server.app import create_app
from graph_task_factory.server.settings import Settings


def document() -> dict:
    """The API's description. The database address is never used: nothing here connects."""
    app = create_app(Settings(database_url="postgresql+psycopg://unused@localhost/unused"))
    return app.openapi()


def text() -> str:
    return json.dumps(document(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    print(text(), end="")
