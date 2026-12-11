"""The engine: connectors, the graph, task generation, validation and solving.

It knows nothing about users, workspaces, HTTP or the platform's database, and
imports nothing from `server`, `dal` or `workers`. That is what lets it run from
the command line alone.
"""
