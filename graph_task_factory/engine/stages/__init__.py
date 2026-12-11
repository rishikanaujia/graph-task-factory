"""The pipeline's stages after the graph is built: propose, author, validate, package.

Each stage depends on the `LLMClient` and `Connector` interfaces, never on a
concrete model client or database (docs/TDD.md, section 3).
"""
