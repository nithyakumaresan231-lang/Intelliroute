"""Unified gateway chat completion endpoints with rate limiting and concurrency control."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.reliability import (
    CircuitBreakerManager,
    ConcurrencyLimiter,
    RedisRateLimiter,
    extract_client_identifier,
)
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse
from app.schemas.common import ErrorResponseSchema
from app.services.gateway_service import GatewayService

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post(
    "/completions",
    response_model=ChatCompletionResponse,
    status_code=status.HTTP_200_OK,
    summary="Create a unified chat completion",
    description=(
        "Execute a non-streaming chat completion using either an explicitly named registered "
        "model or `model='auto'` for resource-aware adaptive routing.\n\n"
        "**Phase 6 resilience controls:**\n"
        "- Redis-backed fixed-window rate limiting (`429` + `Retry-After`).\n"
        "- Bounded in-flight generation concurrency control (`503` + `Retry-After`).\n"
        "- Exponential-backoff retries with jitter for transient provider failures.\n"
        "- Provider/model circuit breaker (`CLOSED` / `OPEN` / `HALF_OPEN`) synced with `provider_health`.\n"
        "- Automatic fallback to next eligible candidate for `model='auto'` (opt-in via `metadata.allow_fallback` for explicit models)."
    ),
    responses={
        400: {"model": ErrorResponseSchema, "description": "Disabled model, streaming requested, or unsupported request parameter."},
        404: {"model": ErrorResponseSchema, "description": "Requested model is not registered."},
        422: {"model": ErrorResponseSchema, "description": "Request payload failed schema validation."},
        429: {"model": ErrorResponseSchema, "description": "Rate limit exceeded (includes Retry-After header)."},
        502: {"model": ErrorResponseSchema, "description": "Upstream provider returned an HTTP error or invalid payload."},
        503: {"model": ErrorResponseSchema, "description": "Provider unreachable, circuit open, concurrency saturated, no eligible model, or DB unavailable."},
        504: {"model": ErrorResponseSchema, "description": "Upstream provider request timed out."},
    },
)
async def create_chat_completion(
    payload: ChatCompletionRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ChatCompletionResponse:
    """Handle unified chat completion requests with rate limiting, concurrency, and persistence."""
    raw_request_id = getattr(request.state, "request_id", None)

    rate_limiter: RedisRateLimiter = getattr(
        request.app.state,
        "rate_limiter",
        RedisRateLimiter(settings),
    )
    rate_result = await rate_limiter.check(extract_client_identifier(request))

    concurrency_limiter: ConcurrencyLimiter = getattr(
        request.app.state,
        "concurrency_limiter",
        ConcurrencyLimiter.from_settings(settings),
    )
    circuit_breaker: CircuitBreakerManager = getattr(
        request.app.state,
        "circuit_breaker",
        CircuitBreakerManager.from_settings(settings),
    )

    async with concurrency_limiter.acquire(request_id=raw_request_id):
        service = GatewayService(
            db,
            settings,
            circuit_breaker=circuit_breaker,
        )
        result = await service.complete_chat(payload, raw_request_id=raw_request_id)

    for header_name, header_val in rate_result.to_headers().items():
        response.headers[header_name] = header_val
    response.headers["X-Request-ID"] = result.id
    return result
