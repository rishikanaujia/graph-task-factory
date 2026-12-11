"""The platform's own database: its models and how sessions on it are made.

This is PostgreSQL holding users, workspaces and, in later slices, connections,
runs and tasks. It is not a customer's database, which only the engine reaches.
"""
