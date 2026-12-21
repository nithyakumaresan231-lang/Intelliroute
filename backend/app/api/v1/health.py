"""Health and readiness endpoints."""

from typing import Any

from fastapi import APIRouter, Depends, Response, status

from app.core.config import Settings, get_settings
from app.services.health import collect_health_report

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """Liveness and dependency status summary (does not expose secrets)."""
    return await collect_health_report(settings)


@router.get("/health/ready")
async def readiness_check(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Strict readiness probe returning HTTP 503 if any core dependency is unavailable."""
    report = await collect_health_report(settings)
    if report["status"] != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return report
