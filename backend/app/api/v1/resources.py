"""System resource telemetry endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.monitoring.resources import ResourceMonitor
from app.schemas.resources import ResourceSnapshotResponse

router = APIRouter(prefix="/resources", tags=["resources"])


@router.get(
    "/current",
    response_model=ResourceSnapshotResponse,
    summary="Get current system resource snapshot",
    description=(
        "Collects current CPU/RAM telemetry via psutil and optional NVIDIA GPU metrics "
        "when supported, clearly marking unavailable fields without fabrication."
    ),
)
async def get_current_resources(
    force_persist: bool = Query(
        default=False,
        description="Persist a new snapshot row even within the sampling interval.",
    ),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ResourceSnapshotResponse:
    """Return latest system resource measurements and persistence status."""
    monitor = ResourceMonitor()
    observation, saved, persisted = monitor.collect_and_persist(
        db,
        settings,
        force_persist=force_persist,
    )
    return ResourceSnapshotResponse(
        id=saved.id if saved is not None else None,
        captured_at=observation.captured_at,
        cpu_percent=observation.cpu_percent,
        memory_used_mb=observation.memory_used_mb,
        memory_available_mb=observation.memory_available_mb,
        memory_total_mb=observation.memory_total_mb,
        gpu_available=observation.gpu_available,
        gpu_utilization_percent=observation.gpu_utilization_percent,
        gpu_memory_used_mb=observation.gpu_memory_used_mb,
        gpu_memory_total_mb=observation.gpu_memory_total_mb,
        source=observation.source,
        persisted=persisted,
    )
