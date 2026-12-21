"""Provider-independent request, response, health, and inventory schemas."""

from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field


class ProviderMessage(BaseModel):
    """Single chat message passed to an LLM provider."""

    role: Literal["system", "user", "assistant"]
    content: str = Field(..., min_length=1, max_length=100_000)


class ProviderGenerationRequest(BaseModel):
    """Normalized non-streaming generation request accepted by any LLMProvider."""

    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    model: str = Field(..., min_length=1, max_length=160)
    messages: list[ProviderMessage] = Field(..., min_length=1, max_length=100)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    stop: list[str] | None = Field(default=None, max_length=16)
    stream: bool = False


class ProviderTokenUsage(BaseModel):
    """Token counts extracted from provider output without fabrication."""

    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class ProviderErrorInfo(BaseModel):
    """Sanitized provider failure metadata."""

    code: str
    message: str
    retryable: bool = False
    status_code: int | None = None


class ProviderGenerationResponse(BaseModel):
    """Normalized provider-independent generation response."""

    request_id: str
    provider: str
    model: str
    content: str | None = None
    usage: ProviderTokenUsage | None = None
    latency_ms: int = Field(..., ge=0)
    status: Literal["succeeded", "failed", "timed_out"]
    finish_reason: str | None = None
    error: ProviderErrorInfo | None = None


class ProviderModelInfo(BaseModel):
    """Model inventory entry reported by a provider."""

    name: str
    size_bytes: int | None = None
    digest: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ProviderHealthStatus(BaseModel):
    """Provider reachability and liveness check output."""

    provider: str
    healthy: bool
    latency_ms: int | None = Field(default=None, ge=0)
    models_available: int | None = Field(default=None, ge=0)
    error: str | None = None
