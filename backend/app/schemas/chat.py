"""Pydantic request and response schemas for POST /api/v1/chat/completions."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    """Single message in an OpenAI-aligned chat completion request."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str = Field(..., min_length=1, max_length=100_000)


class ChatCompletionRequest(BaseModel):
    """Non-streaming chat completion request accepted by IntelliRoute."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "model": "llama3.2:1b",
                "messages": [
                    {"role": "system", "content": "Be concise."},
                    {"role": "user", "content": "Reply with one word: pong"},
                ],
                "temperature": 0.2,
                "max_tokens": 64,
                "metadata": {"source": "swagger-example"},
            }
        },
    )

    model: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description="Registered gateway model name, or 'auto' to invoke adaptive routing.",
    )
    messages: list[ChatMessage] = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Ordered conversation messages.",
    )
    temperature: float | None = Field(
        default=None,
        ge=0.0,
        le=2.0,
        description="Sampling temperature forwarded to the provider when supported.",
    )
    max_tokens: int | None = Field(
        default=None,
        ge=1,
        le=32768,
        description="Maximum completion tokens when supported by the provider.",
    )
    top_p: float | None = Field(
        default=None,
        gt=0.0,
        le=1.0,
        description="Nucleus sampling probability when supported.",
    )
    stop: list[str] | None = Field(
        default=None,
        max_length=16,
        description="Optional stop sequences.",
    )
    stream: bool = Field(
        default=False,
        description="Must be false in Phase 4 (streaming is not yet supported).",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional safe operational metadata (do not include secrets).",
    )


class ChatCompletionMessage(BaseModel):
    """Assistant message returned in a completion choice."""

    role: Literal["assistant"] = "assistant"
    content: str


class ChatCompletionChoice(BaseModel):
    """Single generated completion choice."""

    index: int = 0
    message: ChatCompletionMessage
    finish_reason: str | None = None


class ChatCompletionUsage(BaseModel):
    """Token counts extracted from the provider when available."""

    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class ChatCompletionRoutingInfo(BaseModel):
    """Routing, fallback, and explainability metadata persisted alongside the request."""

    policy_name: str
    policy_version: str
    selected_model: str
    provider: str
    explanation: str
    task_category: str | None = None
    candidates_considered: list[str] | None = None
    excluded_candidates: list[dict[str, Any]] | None = None
    scores: list[dict[str, Any]] | None = None
    fallback_used: bool = False
    original_model: str | None = None
    fallback_attempts: list[dict[str, Any]] | None = None


class ChatCompletionResponse(BaseModel):
    """Normalized OpenAI-aligned response enriched with IntelliRoute gateway metadata."""

    id: str = Field(..., description="Canonical request UUID matching X-Request-ID and request_logs.id.")
    object: Literal["chat.completion"] = "chat.completion"
    created: int = Field(..., description="Unix timestamp (seconds) when the response was produced.")
    model: str = Field(..., description="Selected registered model name.")
    provider: str = Field(..., description="Provider identifier (e.g. 'ollama').")
    status: Literal["succeeded"] = "succeeded"
    latency_ms: int = Field(..., ge=0, description="Measured provider latency in milliseconds.")
    choices: list[ChatCompletionChoice]
    usage: ChatCompletionUsage | None = None
    routing: ChatCompletionRoutingInfo
