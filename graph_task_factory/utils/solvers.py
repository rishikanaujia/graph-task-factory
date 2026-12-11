"""The ways a solver can be shown a database, by name.

The engine's `SolverKind` is what carries each out. The names live here too
because the API checks what a person asks for and never imports the engine; a
test holds the two to each other.
"""

from __future__ import annotations

# In the order they are offered: each is given more than the one before.
WAYS_OF_SHOWING = ("schema only", "schema with values", "grounded")
