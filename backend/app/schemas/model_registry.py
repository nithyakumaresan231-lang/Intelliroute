"""Pydantic response schemas for the model registry API."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field


class ModelHealthSchema(BaseModel):
    """Latest health status for a registered model/provider."""

    model_config = ConfigDict(from_attributes=True)

    state: str = "unknown"
    consecutive_failures: int = 0
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_latency_ms: int | None = None
    updated_at: datetime | None = None


class ModelConfigSchema(BaseModel):
    """Gateway model registry entry returned by the API."""

    id: uuid.UUID
    name: str
    provider: str
    provider_model_name: str
    base_url: str | None = None
    enabled: bool
    priority: int
    capability_tags: list[str] = Field(default_factory=list)
    context_window: int | None = None
    estimated_memory_mb: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    health: ModelHealthSchema
    created_at: datetime
    updated_at: datetime


class ModelListResponse(BaseModel):
    """Envelope for GET /api/v1/models."""

    models: list[ModelConfigSchema]
    total: int
