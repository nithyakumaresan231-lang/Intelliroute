"""Repository for resource_snapshots persistence operations."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.resource_snapshot import ResourceSnapshot


class ResourceSnapshotRepository:
    """Data-access layer for host/container resource telemetry snapshots."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_latest(self) -> ResourceSnapshot | None:
        """Return the most recently captured resource snapshot."""
        stmt = select(ResourceSnapshot).order_by(ResourceSnapshot.captured_at.desc()).limit(1)
        return self._db.scalar(stmt)

    def create(
        self,
        *,
        cpu_percent: float | None,
        memory_used_mb: int | None,
        memory_available_mb: int | None,
        gpu_available: bool,
        gpu_utilization_percent: float | None,
        gpu_memory_used_mb: int | None,
        gpu_memory_total_mb: int | None,
        source: dict[str, Any],
    ) -> ResourceSnapshot:
        """Insert and flush a new resource_snapshots record."""
        snapshot = ResourceSnapshot(
            cpu_percent=cpu_percent,
            memory_used_mb=memory_used_mb,
            memory_available_mb=memory_available_mb,
            gpu_available=gpu_available,
            gpu_utilization_percent=gpu_utilization_percent,
            gpu_memory_used_mb=gpu_memory_used_mb,
            gpu_memory_total_mb=gpu_memory_total_mb,
            source=dict(source),
        )
        self._db.add(snapshot)
        self._db.flush()
        return snapshot
