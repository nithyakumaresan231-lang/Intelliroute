"""Provider factory for resolving LLMProvider adapters from configuration."""

from collections.abc import Callable

from app.core.config import Settings
from app.core.exceptions import UnsupportedProviderError
from app.models.model_config import ModelConfig
from app.providers.base import LLMProvider
from app.providers.ollama import OllamaProvider

ProviderBuilder = Callable[[Settings, str | None], LLMProvider]


def _build_ollama_provider(settings: Settings, base_url: str | None) -> LLMProvider:
    resolved_url = base_url.strip() if isinstance(base_url, str) and base_url.strip() else settings.ollama_base_url
    return OllamaProvider(
        base_url=resolved_url,
        connect_timeout=settings.provider_connect_timeout_seconds,
        request_timeout=settings.provider_request_timeout_seconds,
        health_timeout=settings.healthcheck_timeout_seconds,
    )


class ProviderFactory:
    """Registry-backed factory resolving LLMProvider instances without hardcoding callers."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._builders: dict[str, ProviderBuilder] = {}
        self.register("ollama", _build_ollama_provider)

    def register(self, provider_name: str, builder: ProviderBuilder) -> None:
        """Register or replace a provider adapter builder."""
        normalized = provider_name.strip().lower()
        if not normalized:
            raise ValueError("provider_name must not be empty")
        self._builders[normalized] = builder

    def supported_providers(self) -> list[str]:
        """Return sorted list of registered provider identifiers."""
        return sorted(self._builders.keys())

    def get_provider(
        self,
        provider_name: str,
        *,
        base_url: str | None = None,
    ) -> LLMProvider:
        """Resolve an LLMProvider adapter for the given provider identifier."""
        normalized = provider_name.strip().lower()
        builder = self._builders.get(normalized)
        if builder is None:
            raise UnsupportedProviderError(
                f"Provider '{provider_name}' is not supported.",
                details={
                    "provider": provider_name,
                    "supported_providers": self.supported_providers(),
                },
            )
        return builder(self._settings, base_url)

    def from_model_config(self, model_config: ModelConfig) -> LLMProvider:
        """Resolve the configured LLMProvider adapter for a ModelConfig record."""
        return self.get_provider(
            model_config.provider,
            base_url=model_config.base_url,
        )
