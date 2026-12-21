"""Abstract base interface for LLM provider adapters."""

from abc import ABC, abstractmethod

from app.schemas.provider import (
    ProviderGenerationRequest,
    ProviderGenerationResponse,
    ProviderHealthStatus,
    ProviderModelInfo,
)


class LLMProvider(ABC):
    """Provider-neutral contract implemented by all model runtime adapters."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Canonical provider identifier (for example, 'ollama')."""

    @abstractmethod
    async def generate(
        self,
        request: ProviderGenerationRequest,
    ) -> ProviderGenerationResponse:
        """Execute a non-streaming generation call and return normalized output."""

    @abstractmethod
    async def health_check(self) -> ProviderHealthStatus:
        """Check whether the provider endpoint is reachable and responsive."""

    @abstractmethod
    async def list_models(self) -> list[ProviderModelInfo]:
        """List models currently available on this provider without pulling new ones."""
