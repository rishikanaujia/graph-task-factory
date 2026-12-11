"""The API. It stores records and, in later slices, sends jobs.

It never imports the engine or the workers, never connects to a customer's
database, and never calls a model (docs/TDD.md, section 1).
"""
