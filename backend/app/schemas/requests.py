"""Pydantic schemas for request history and routing decision detail endpoints."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field


class RequestLogSummarySchema(BaseModel):
    """Paginated summary item for GET /api/v1/requests."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    status: str
    requested_model: str
    selected_model: str | None = None
    provider: str | None = None
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    error_code: str | None = None
    policy_name: str | None = None
    policy_version: str | None = None


class RequestListResponse(BaseModel):
    """Paginated response envelope for GET /api/v1/requests."""

    items: list[RequestLogSummarySchema]
    total: int
    limit: int
    offset: int


class RoutingDecisionDetailSchema(BaseModel):
    """Explainable routing trace returned by GET /api/v1/requests/{request_id}."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_id: uuid.UUID
    created_at: datetime
    policy_name: str
    policy_version: str
    selected_model_id: uuid.UUID | None = None
    explanation: str
    decision_trace: dict[str, Any] = Field(default_factory=dict)


class RequestDetailResponse(BaseModel):
    """Full sanitized request outcome and routing decision explanation."""

    id: uuid.UUID
    created_at: datetime
    status: str
    requested_model: str
    selected_model: str | None = None
    provider: str | None = None
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    request_metadata: dict[str, Any] = Field(default_factory=dict)
    policy_name: str | None = None
    policy_version: str | None = None
    routing_decision: RoutingDecisionDetailSchema | None = None
