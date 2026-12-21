"""Repository for model_configs persistence operations."""

from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.model_config import ModelConfig


class ModelConfigRepository:
    """Data-access layer for configured LLM models."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_models(self, *, enabled_only: bool = True) -> list[ModelConfig]:
        """Return configured models ordered by priority ascending, then name."""
        stmt = select(ModelConfig)
        if enabled_only:
            stmt = stmt.where(ModelConfig.enabled.is_(True))
        stmt = stmt.order_by(ModelConfig.priority.asc(), ModelConfig.name.asc())
        return list(self._db.scalars(stmt).all())

    def get_by_name(self, name: str) -> ModelConfig | None:
        """Fetch a model configuration by unique gateway name."""
        stmt = select(ModelConfig).where(ModelConfig.name == name)
        return self._db.scalar(stmt)

    def get_by_id(self, model_id: uuid.UUID) -> ModelConfig | None:
        """Fetch a model configuration by primary key UUID."""
        stmt = select(ModelConfig).where(ModelConfig.id == model_id)
        return self._db.scalar(stmt)

    def create(
        self,
        *,
        name: str,
        provider: str,
        provider_model_name: str,
        base_url: str | None = None,
        enabled: bool = True,
        priority: int = 100,
        capability_tags: list[str] | None = None,
        context_window: int | None = None,
        estimated_memory_mb: int | None = None,
        model_metadata: dict[str, Any] | None = None,
    ) -> ModelConfig:
        """Insert a new model_configs record."""
        record = ModelConfig(
            name=name,
            provider=provider,
            provider_model_name=provider_model_name,
            base_url=base_url,
            enabled=enabled,
            priority=priority,
            capability_tags=list(capability_tags or []),
            context_window=context_window,
            estimated_memory_mb=estimated_memory_mb,
            model_metadata=dict(model_metadata or {}),
        )
        self._db.add(record)
        self._db.flush()
        return record

    def upsert_seed(
        self,
        *,
        name: str,
        provider: str,
        provider_model_name: str,
        model_metadata: dict[str, Any] | None = None,
    ) -> tuple[ModelConfig, bool]:
        """Idempotently seed a verified model without overwriting user settings."""
        existing = self.get_by_name(name)
        if existing is not None:
            if model_metadata:
                merged = dict(existing.model_metadata or {})
                merged.update(model_metadata)
                existing.model_metadata = merged
                self._db.flush()
            return existing, False

        created = self.create(
            name=name,
            provider=provider,
            provider_model_name=provider_model_name,
            enabled=True,
            priority=100,
            capability_tags=[],
            context_window=None,
            estimated_memory_mb=None,
            model_metadata=model_metadata or {},
        )
        return created, True
