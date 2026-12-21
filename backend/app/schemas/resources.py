"""Pydantic schemas for resource telemetry endpoints."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, Field


class ResourceSnapshotResponse(BaseModel):
    """Current host/container resource observation distinguishing measured vs unavailable signals."""

    id: uuid.UUID | None = None
    captured_at: datetime
    cpu_percent: float | None = None
    memory_used_mb: int | None = None
    memory_available_mb: int | None = None
    memory_total_mb: int | None = None
    gpu_available: bool = False
    gpu_utilization_percent: float | None = None
    gpu_memory_used_mb: int | None = None
    gpu_memory_total_mb: int | None = None
    source: dict[str, Any] = Field(default_factory=dict)
    persisted: bool = False
