"""Model access: the interface every agent uses, and its implementations.

This slice has the interface and a scripted stand-in for tests. The LiteLLM and
Ollama clients are roadmap slice E5 (docs/TDD.md, section 5).
"""

from __future__ import annotations

from graph_task_factory.engine.llm.base import LLMClient, Role
from graph_task_factory.engine.llm.fake import KeyedLLM, ScriptedLLM

__all__ = ["KeyedLLM", "LLMClient", "Role", "ScriptedLLM"]
