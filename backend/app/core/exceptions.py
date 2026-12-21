"""Standardized API error types and FastAPI exception handlers."""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger, request_id_ctx

logger = get_logger(__name__)


class AppError(Exception):
    """Base application exception rendered into the standard error envelope."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        code: str = "internal_error",
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details
        self.headers = headers


class BadRequestError(AppError):
    """400 Bad Request application error."""

    def __init__(self, message: str = "Invalid request.", details: Any = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_400_BAD_REQUEST,
            code="bad_request",
            details=details,
        )


class NotFoundError(AppError):
    """404 Not Found application error."""

    def __init__(self, message: str = "Resource not found.", details: Any = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            details=details,
        )


class ServiceUnavailableError(AppError):
    """503 Service Unavailable application error."""

    def __init__(
        self,
        message: str = "One or more required services are unavailable.",
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            details=details,
        )


class GatewayTimeoutError(AppError):
    """504 Gateway Timeout application error."""

    def __init__(
        self,
        message: str = "Upstream provider request timed out.",
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code="gateway_timeout",
            details=details,
        )


class ModelDisabledError(AppError):
    """400 error raised when a requested registered model is disabled."""

    def __init__(
        self,
        message: str = "Requested model is currently disabled.",
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_400_BAD_REQUEST,
            code="model_disabled",
            details=details,
        )


class ModelUnavailableError(ServiceUnavailableError):
    """503 error raised when a registered model is unavailable in its provider."""

    def __init__(
        self,
        message: str = "Requested model is unavailable in the provider.",
        details: Any = None,
    ) -> None:
        AppError.__init__(
            self,
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="model_unavailable",
            details=details,
        )


class NoEligibleModelError(ServiceUnavailableError):
    """503 error raised when adaptive/policy routing finds no eligible model."""

    def __init__(
        self,
        message: str = "No eligible model candidates are available to handle this request.",
        details: Any = None,
    ) -> None:
        AppError.__init__(
            self,
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="no_eligible_model",
            details=details,
        )


class UnsupportedProviderError(BadRequestError):
    """400 error raised when no adapter is registered for a provider name."""

    def __init__(
        self,
        message: str = "Unsupported LLM provider.",
        details: Any = None,
    ) -> None:
        AppError.__init__(
            self,
            message,
            status_code=status.HTTP_400_BAD_REQUEST,
            code="unsupported_provider",
            details=details,
        )


class ProviderConnectionError(ServiceUnavailableError):
    """503 error raised when a provider endpoint cannot be reached."""

    def __init__(
        self,
        message: str = "Provider endpoint is unreachable.",
        details: Any = None,
    ) -> None:
        AppError.__init__(
            self,
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="provider_unavailable",
            details=details,
        )


class ProviderTimeoutError(GatewayTimeoutError):
    """504 error raised when a provider request exceeds its timeout."""

    def __init__(
        self,
        message: str = "Provider request timed out.",
        details: Any = None,
    ) -> None:
        AppError.__init__(
            self,
            message,
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code="provider_timeout",
            details=details,
        )


class ProviderBadResponseError(AppError):
    """502 error raised when a provider returns a malformed or invalid payload."""

    def __init__(
        self,
        message: str = "Provider returned an invalid response.",
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="provider_bad_response",
            details=details,
        )


class CircuitBreakerOpenError(ServiceUnavailableError):
    """503 error raised when a model/provider circuit breaker is open."""

    def __init__(
        self,
        message: str = "Provider circuit breaker is open; requests are temporarily blocked.",
        details: Any = None,
    ) -> None:
        AppError.__init__(
            self,
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="circuit_open",
            details=details,
        )


class RateLimitExceededError(AppError):
    """429 error raised when a client exceeds the configured request rate limit."""

    def __init__(
        self,
        message: str = "Rate limit exceeded. Please retry later.",
        *,
        retry_after_seconds: int = 1,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        merged_headers = {"Retry-After": str(max(1, retry_after_seconds))}
        if headers:
            merged_headers.update(headers)
        super().__init__(
            message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="rate_limit_exceeded",
            details=details,
            headers=merged_headers,
        )


class ConcurrencyLimitExceededError(AppError):
    """503 error raised when concurrent generation capacity is saturated."""

    def __init__(
        self,
        message: str = "Server is handling maximum concurrent generation requests.",
        *,
        retry_after_seconds: int = 1,
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="concurrency_limit_exceeded",
            details=details,
            headers={"Retry-After": str(max(1, retry_after_seconds))},
        )


def build_error_payload(
    *,
    code: str,
    message: str,
    request_id: str | None = None,
    details: Any = None,
) -> dict[str, Any]:
    """Build the standardized JSON error response envelope."""
    error_body: dict[str, Any] = {
        "code": code,
        "message": message,
        "request_id": request_id or request_id_ctx.get(),
    }
    if details is not None:
        error_body["details"] = details
    return {"error": error_body}


def _extract_request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or request_id_ctx.get()


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers on the FastAPI application."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        req_id = _extract_request_id(request)
        logger.warning(
            "Application error handled",
            extra={
                "error_code": exc.code,
                "status_code": exc.status_code,
                "path": request.url.path,
            },
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                code=exc.code,
                message=exc.message,
                request_id=req_id,
                details=exc.details,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        req_id = _extract_request_id(request)
        sanitized_errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "message": err.get("msg", "Invalid value"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        logger.info(
            "Request validation failed",
            extra={
                "path": request.url.path,
                "error_count": len(sanitized_errors),
            },
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=build_error_payload(
                code="validation_error",
                message="Request validation failed.",
                request_id=req_id,
                details=sanitized_errors,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        req_id = _extract_request_id(request)
        code = "not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
        message = exc.detail if isinstance(exc.detail, str) else "HTTP request error."
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                code=code,
                message=message,
                request_id=req_id,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_sqlalchemy_error(
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        req_id = _extract_request_id(request)
        logger.warning(
            "Database operation failed",
            extra={"path": request.url.path, "error_type": type(exc).__name__},
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=build_error_payload(
                code="service_unavailable",
                message="Database service is currently unavailable.",
                request_id=req_id,
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        req_id = _extract_request_id(request)
        logger.exception(
            "Unhandled server exception",
            extra={"path": request.url.path},
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_payload(
                code="internal_server_error",
                message="An unexpected internal error occurred.",
                request_id=req_id,
            ),
        )
