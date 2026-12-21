"""Provider validation and generation execution service (non-routing Phase 3 layer)."""

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    ModelDisabledError,
    ModelUnavailableError,
    NotFoundError,
)
from app.database.repositories import ModelConfigRepository, ProviderHealthRepository
from app.models.model_config import ModelConfig
from app.providers.base import LLMProvider
from app.providers.factory import ProviderFactory
from app.schemas.provider import (
    ProviderGenerationRequest,
    ProviderGenerationResponse,
)


class ProviderService:
    """Validates model registration/availability and delegates generation to a provider adapter."""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        *,
        factory: ProviderFactory | None = None,
    ) -> None:
        self._db = db
        self._settings = settings
        self._models = ModelConfigRepository(db)
        self._health = ProviderHealthRepository(db)
        self._factory = factory or ProviderFactory(settings)

    async def validate_and_resolve(
        self,
        model_name: str,
    ) -> tuple[ModelConfig, LLMProvider]:
        """Verify model is registered, enabled, and currently available on its provider."""
        model_config = self._models.get_by_name(model_name)
        if model_config is None:
            raise NotFoundError(
                f"Model '{model_name}' is not registered.",
                details={"model": model_name},
            )

        if not model_config.enabled:
            raise ModelDisabledError(
                f"Model '{model_name}' is currently disabled.",
                details={"model": model_name},
            )

        provider = self._factory.from_model_config(model_config)
        try:
            available_models = await provider.list_models()
        except Exception:
            self._health.upsert_status(
                provider=model_config.provider,
                model_name=model_config.name,
                state="unavailable",
                is_success=False,
            )
            self._db.commit()
            raise

        available_names = {entry.name for entry in available_models}
        if model_config.provider_model_name not in available_names:
            self._health.upsert_status(
                provider=model_config.provider,
                model_name=model_config.name,
                state="unavailable",
                is_success=False,
            )
            self._db.commit()
            raise ModelUnavailableError(
                f"Model '{model_name}' is not available in provider '{model_config.provider}'.",
                details={
                    "model": model_name,
                    "provider": model_config.provider,
                    "provider_model_name": model_config.provider_model_name,
                },
            )

        return model_config, provider

    async def generate_with_model(
        self,
        request: ProviderGenerationRequest,
    ) -> ProviderGenerationResponse:
        """Validate model eligibility, invoke provider.generate(), and return normalized output."""
        model_config, provider = await self.validate_and_resolve(request.model)
        provider_request = request.model_copy(
            update={"model": model_config.provider_model_name}
        )
        response = await provider.generate(provider_request)

        if response.status == "succeeded":
            self._health.upsert_status(
                provider=model_config.provider,
                model_name=model_config.name,
                state="healthy",
                latency_ms=response.latency_ms,
                is_success=True,
            )
        else:
            state = "unavailable" if response.error and response.error.code in {
                "provider_unavailable",
                "model_unavailable",
            } else "degraded"
            self._health.upsert_status(
                provider=model_config.provider,
                model_name=model_config.name,
                state=state,
                latency_ms=response.latency_ms,
                is_success=False,
            )
        self._db.commit()

        return response.model_copy(update={"model": model_config.name})
