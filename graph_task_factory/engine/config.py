"""Model settings, read from the environment.

Every setting is an environment variable documented in `.env.example`. Nothing
here reads a file: the command line loads `.env` into the environment first.

Two providers (docs/TDD.md, section 5): a LiteLLM proxy and a local Ollama
model. Each agent role names one. There is no fallback between them.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from graph_task_factory.engine.errors import LLMError
from graph_task_factory.engine.llm.base import Role


class Provider(StrEnum):
    LITELLM = "litellm"
    OLLAMA = "ollama"


class RoleModel(BaseModel):
    """Which provider and model one role uses."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Provider
    model: str


class ModelSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    litellm_base_url: str = ""
    # SecretStr so that printing or logging the settings never shows it.
    litellm_api_key: SecretStr = SecretStr("")
    litellm_default_model: str = ""
    ollama_base_url: str = "http://localhost:11434"
    local_llm_model: str = "qwen3:8b"
    # Sent with every Ollama request. Ollama's own default context is smaller
    # than a long prompt and cuts it without an error.
    ollama_num_ctx: int = Field(default=12288, ge=512)
    # Most tokens one answer may be. Without a limit, a small model that starts
    # repeating itself writes until the request times out.
    ollama_num_predict: int = Field(default=4096, ge=1)
    # "Thinking" output slows replies and breaks structured answers on small models.
    ollama_think: bool = False
    # Most tokens one LiteLLM answer may be.
    max_output_tokens: int = Field(default=4096, ge=1)
    default_provider: Provider = Provider.LITELLM
    # Seconds. A local model on a busy laptop can take minutes for one answer.
    request_timeout_sec: float = Field(default=600.0, gt=0)
    connect_timeout_sec: float = Field(default=10.0, gt=0)
    roles: dict[Role, RoleModel] = Field(default_factory=dict)

    def for_role(self, role: Role) -> RoleModel:
        """The provider and model a role uses: its own setting, else the default
        provider and that provider's default model."""
        chosen = self.roles.get(role)
        if chosen is not None:
            return chosen
        return RoleModel(provider=self.default_provider, model=self.default_model(self.default_provider))

    def with_roles(self, chosen: dict[str, dict[str, str]]) -> ModelSettings:
        """These settings with some roles given another provider and model.

        `chosen` is `{"author": {"provider": ..., "model": ...}}`.

        For work that names its own models. The addresses and the key stay as
        they are; only which model each role asks for changes. Raises `LLMError`
        for a role or a provider that is not one.
        """
        roles = dict(self.roles)
        for name, wanted in chosen.items():
            try:
                roles[Role(name)] = RoleModel(provider=Provider(wanted["provider"]), model=wanted["model"])
            except (ValueError, KeyError, TypeError) as e:
                raise LLMError(f"The model named for {name!r} cannot be used") from e
        return self.model_copy(update={"roles": roles})

    def default_model(self, provider: Provider) -> str:
        return self.litellm_default_model if provider is Provider.LITELLM else self.local_llm_model

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ModelSettings:
        """Settings from environment variables. An unset or empty variable takes its default.

        Raises `LLMError` naming the variable when a value cannot be used, so a
        typing mistake is reported and not silently replaced by a default.
        """

        def get(name: str) -> str | None:
            value = env.get(name, "").strip()
            return value or None

        def provider(name: str) -> Provider | None:
            value = get(name)
            if value is None:
                return None
            try:
                return Provider(value.lower())
            except ValueError:
                raise LLMError(f"{name} must be litellm or ollama, not {value!r}") from None

        fields: dict[str, object] = {}
        for field, name in (
            ("litellm_base_url", "LITELLM_BASE_URL"),
            ("litellm_api_key", "LITELLM_API_KEY"),
            ("litellm_default_model", "LITELLM_DEFAULT_MODEL"),
            ("ollama_base_url", "OLLAMA_BASE_URL"),
            ("local_llm_model", "LOCAL_LLM_MODEL"),
        ):
            if (value := get(name)) is not None:
                fields[field] = value
        for field, name, convert in (
            ("ollama_num_ctx", "OLLAMA_NUM_CTX", int),
            ("ollama_num_predict", "OLLAMA_NUM_PREDICT", int),
            ("max_output_tokens", "LLM_MAX_OUTPUT_TOKENS", int),
            ("request_timeout_sec", "LLM_REQUEST_TIMEOUT_SEC", float),
            ("connect_timeout_sec", "LLM_CONNECT_TIMEOUT_SEC", float),
        ):
            if (value := get(name)) is not None:
                try:
                    fields[field] = convert(value)
                except ValueError:
                    raise LLMError(f"{name} must be a number, not {value!r}") from None
        if (value := get("OLLAMA_THINK")) is not None:
            if value.lower() not in ("true", "false", "1", "0", "yes", "no"):
                raise LLMError(f"OLLAMA_THINK must be true or false, not {value!r}")
            fields["ollama_think"] = value.lower() in ("true", "1", "yes")
        if (chosen := provider("DEFAULT_PROVIDER")) is not None:
            fields["default_provider"] = chosen

        settings = cls(**fields)  # type: ignore[arg-type]
        roles: dict[Role, RoleModel] = {}
        for role in Role:
            prefix = role.value.upper()
            role_provider, role_model = provider(f"{prefix}_PROVIDER"), get(f"{prefix}_MODEL")
            if role_provider is None and role_model is None:
                continue
            used = role_provider or settings.default_provider
            roles[role] = RoleModel(provider=used, model=role_model or settings.default_model(used))
        return settings.model_copy(update={"roles": roles})
