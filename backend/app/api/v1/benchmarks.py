"""Read-only endpoints exposing completed Phase 8 benchmark reports."""

from typing import Any

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.schemas.benchmarks import BenchmarkLatestResponse, BenchmarkRunListResponse
from app.schemas.common import ErrorResponseSchema
from app.services.benchmark_service import BenchmarkReportService

router = APIRouter(prefix="/benchmarks", tags=["benchmarks"])


def _get_service(settings: Settings = Depends(get_settings)) -> BenchmarkReportService:
    return BenchmarkReportService(settings.resolve_benchmark_reports_dir())


@router.get(
    "/runs",
    response_model=BenchmarkRunListResponse,
    summary="List completed benchmark reports",
)
async def list_benchmark_runs(
    service: BenchmarkReportService = Depends(_get_service),
) -> BenchmarkRunListResponse:
    """Return actual saved benchmark runs without fabricating history."""
    return service.list_runs()


@router.get(
    "/latest",
    response_model=BenchmarkLatestResponse,
    summary="Get latest completed benchmark report",
)
async def get_latest_benchmark(
    service: BenchmarkReportService = Depends(_get_service),
) -> BenchmarkLatestResponse:
    """Return the latest saved benchmark report, or no_runs when empty."""
    return service.get_latest()


@router.get(
    "/runs/{run_id}",
    summary="Get detailed benchmark report by run ID",
    responses={
        400: {"model": ErrorResponseSchema, "description": "Invalid run_id."},
        404: {"model": ErrorResponseSchema, "description": "Benchmark run not found."},
    },
)
async def get_benchmark_run(
    run_id: str,
    service: BenchmarkReportService = Depends(_get_service),
) -> dict[str, Any]:
    """Return the full JSON artifact for a completed benchmark run."""
    return service.get_run(run_id)
