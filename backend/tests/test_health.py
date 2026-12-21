"""Unit and integration tests for health, readiness, and CORS behavior."""

from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings
from app.main import create_app
from app.services import health as health_service


def _build_client(monkeypatch: pytest.MonkeyPatch, *, db_ok: bool = True, redis_ok: bool = True, ollama_ok: bool = True) -> TestClient:
    monkeypatch.setattr(
        health_service,
        "check_database_health",
        lambda _cfg: {"status": "healthy" if db_ok else "unhealthy", "latency_ms": 1.2},
    )
    monkeypatch.setattr(
        health_service,
        "check_redis_health",
        lambda _cfg: {"status": "healthy" if redis_ok else "unhealthy", "latency_ms": 0.8},
    )

    async def _mock_ollama(_cfg: Settings) -> dict[str, Any]:
        if ollama_ok:
            return {"status": "healthy", "latency_ms": 2.5, "models_available": 1}
        return {"status": "unhealthy", "latency_ms": 2.5, "detail": "Ollama unreachable"}

    monkeypatch.setattr(health_service, "check_ollama_health", _mock_ollama)

    settings = Settings(_env_file=None, app_env="development", database_url="")
    return TestClient(create_app(settings))


def test_health_and_readiness_all_healthy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify /health and /health/ready return 200 when all dependencies are healthy."""
    client = _build_client(monkeypatch, db_ok=True, redis_ok=True, ollama_ok=True)

    for path in ("/health", "/api/v1/health", "/health/ready", "/api/v1/health/ready"):
        response = client.get(path)
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ok"
        assert payload["service"] == "IntelliRoute"
        assert payload["checks"]["database"]["status"] == "healthy"
        assert payload["checks"]["redis"]["status"] == "healthy"
        assert payload["checks"]["ollama"]["status"] == "healthy"


def test_health_degraded_and_readiness_503(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify /health reports degraded (200) and /health/ready returns 503 on outage."""
    client = _build_client(monkeypatch, db_ok=True, redis_ok=False, ollama_ok=True)

    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "degraded"
    assert health_resp.json()["checks"]["redis"]["status"] == "unhealthy"

    ready_resp = client.get("/health/ready")
    assert ready_resp.status_code == 503
    assert ready_resp.json()["status"] == "degraded"


def test_cors_allows_configured_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify CORS headers allow configured origin and omit unknown origins."""
    client = _build_client(monkeypatch)

    allowed = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"

    disallowed = client.get("/health", headers={"Origin": "http://evil.example.com"})
    assert disallowed.status_code == 200
    assert "access-control-allow-origin" not in disallowed.headers
