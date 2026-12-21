"""Unit tests for structured JSON logging and standardized API error handling."""

import json
import logging

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.core.logging import JsonLogFormatter, request_id_ctx
from app.main import create_app


class _SamplePayload(BaseModel):
    count: int


def _create_test_client() -> TestClient:
    settings = Settings(_env_file=None, app_env="development", database_url="")
    app = create_app(settings)

    router = APIRouter()

    @router.get("/test/not-found")
    async def raise_not_found() -> None:
        raise NotFoundError("Item was not found.", details={"item_id": "abc"})

    @router.post("/test/validate")
    async def validate_body(payload: _SamplePayload) -> dict[str, int]:
        return {"count": payload.count}

    @router.get("/test/crash")
    async def crash() -> None:
        raise RuntimeError("secret-dsn=postgresql://user:pass@postgres:5432/db")

    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def test_json_log_formatter_emits_structured_fields() -> None:
    """Verify JsonLogFormatter produces valid JSON with request correlation."""
    formatter = JsonLogFormatter(service_name="IntelliRoute", environment="test")
    token = request_id_ctx.set("req-123")
    try:
        record = logging.LogRecord(
            name="app.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=10,
            msg="Test structured log",
            args=(),
            exc_info=None,
        )
        record.duration_ms = 12.5
        parsed = json.loads(formatter.format(record))
    finally:
        request_id_ctx.reset(token)

    assert parsed["level"] == "INFO"
    assert parsed["service"] == "IntelliRoute"
    assert parsed["environment"] == "test"
    assert parsed["message"] == "Test structured log"
    assert parsed["request_id"] == "req-123"
    assert parsed["duration_ms"] == 12.5
    assert "timestamp" in parsed


def test_app_error_and_request_id_propagation() -> None:
    """Verify AppError renders standardized envelope and preserves X-Request-ID."""
    client = _create_test_client()
    response = client.get("/test/not-found", headers={"X-Request-ID": "trace-xyz"})
    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "trace-xyz"
    body = response.json()
    assert body == {
        "error": {
            "code": "not_found",
            "message": "Item was not found.",
            "request_id": "trace-xyz",
            "details": {"item_id": "abc"},
        }
    }


def test_validation_error_envelope() -> None:
    """Verify 422 validation errors use standardized envelope."""
    client = _create_test_client()
    response = client.post("/test/validate", json={"count": "not-an-int"})
    assert response.status_code == 422
    assert "X-Request-ID" in response.headers
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"] == "Request validation failed."
    assert len(body["error"]["details"]) == 1
    assert body["error"]["details"][0]["loc"] == ["body", "count"]


def test_unhandled_exception_hides_internal_details() -> None:
    """Verify 500 error never leaks internal exception text or secrets."""
    client = _create_test_client()
    response = client.get("/test/crash")
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_server_error"
    assert body["error"]["message"] == "An unexpected internal error occurred."
    assert "secret-dsn" not in response.text
    assert "postgresql://" not in response.text
