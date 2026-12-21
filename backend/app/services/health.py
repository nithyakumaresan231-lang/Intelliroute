"""Dependency readiness and health check probes for PostgreSQL, Redis, and Ollama."""

import time
from typing import Any

import anyio
import httpx
from redis import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.logging import get_logger
from app.database.session import check_database_health

logger = get_logger(__name__)


def check_redis_health(settings: Settings) -> dict[str, Any]:
    """Probe Redis connectivity with PING using a bounded timeout."""
    if not settings.redis_url:
        return {
            "status": "unconfigured",
            "latency_ms": None,
            "detail": "REDIS_URL is not set",
        }

    started = time.perf_counter()
    client: Redis | None = None
    try:
        client = Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=settings.healthcheck_timeout_seconds,
            socket_timeout=settings.healthcheck_timeout_seconds,
        )
        ok = bool(client.ping())
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        if ok:
            return {"status": "healthy", "latency_ms": latency_ms}
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "detail": "Redis PING returned false",
        }
    except RedisError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning("Redis readiness check failed", extra={"error_type": type(exc).__name__})
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "detail": f"Redis check failed ({type(exc).__name__})",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning("Redis readiness check errored", extra={"error_type": type(exc).__name__})
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "detail": f"Redis check failed ({type(exc).__name__})",
        }
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


async def check_ollama_health(settings: Settings) -> dict[str, Any]:
    """Probe Ollama HTTP API connectivity without pulling or modifying models."""
    if not settings.ollama_base_url:
        return {
            "status": "unconfigured",
            "latency_ms": None,
            "detail": "OLLAMA_BASE_URL is not set",
        }

    url = f"{settings.ollama_base_url.rstrip('/')}/api/tags"
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=settings.healthcheck_timeout_seconds) as client:
            response = await client.get(url)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        if response.status_code == 200:
            payload = response.json()
            models = payload.get("models", [])
            return {
                "status": "healthy",
                "latency_ms": latency_ms,
                "models_available": len(models) if isinstance(models, list) else 0,
            }
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "detail": f"Ollama returned HTTP {response.status_code}",
        }
    except httpx.HTTPError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning("Ollama readiness check failed", extra={"error_type": type(exc).__name__})
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "detail": f"Ollama check failed ({type(exc).__name__})",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning("Ollama readiness check errored", extra={"error_type": type(exc).__name__})
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "detail": f"Ollama check failed ({type(exc).__name__})",
        }


async def collect_health_report(settings: Settings) -> dict[str, Any]:
    """Collect liveness and dependency readiness statuses without exposing secrets."""
    db_status = await anyio.to_thread.run_sync(check_database_health, settings)
    redis_status = await anyio.to_thread.run_sync(check_redis_health, settings)
    ollama_status = await check_ollama_health(settings)

    checks = {
        "database": db_status,
        "redis": redis_status,
        "ollama": ollama_status,
    }
    all_healthy = all(item.get("status") == "healthy" for item in checks.values())

    return {
        "status": "ok" if all_healthy else "degraded",
        "service": settings.app_name,
        "environment": settings.app_env,
        "checks": checks,
    }
