"""System resource monitoring using psutil with optional NVIDIA GPU telemetry."""

from dataclasses import dataclass
from datetime import datetime, timezone
import shutil
import subprocess
from typing import Any

import psutil
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import get_logger
from app.database.repositories.resource_snapshot import ResourceSnapshotRepository
from app.models.resource_snapshot import ResourceSnapshot

logger = get_logger(__name__)

_MIB = 1024 * 1024


@dataclass(frozen=True)
class ResourceObservation:
    """Point-in-time system resource observation separating measured vs unavailable data."""

    captured_at: datetime
    cpu_percent: float | None
    memory_used_mb: int | None
    memory_available_mb: int | None
    memory_total_mb: int | None
    gpu_available: bool
    gpu_utilization_percent: float | None
    gpu_memory_used_mb: int | None
    gpu_memory_total_mb: int | None
    source: dict[str, Any]

    @property
    def gpu_memory_available_mb(self) -> int | None:
        if (
            self.gpu_available
            and self.gpu_memory_total_mb is not None
            and self.gpu_memory_used_mb is not None
        ):
            return max(0, self.gpu_memory_total_mb - self.gpu_memory_used_mb)
        return None


def _probe_nvidia_gpu() -> tuple[bool, float | None, int | None, int | None, str]:
    """Query nvidia-smi if available; return unavailable cleanly when unsupported."""
    binary = shutil.which("nvidia-smi")
    if not binary:
        return False, None, None, None, "nvidia_smi_not_found"

    try:
        proc = subprocess.run(
            [
                binary,
                "--query-gpu=utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, None, None, None, f"nvidia_smi_error:{type(exc).__name__}"

    if proc.returncode != 0 or not proc.stdout.strip():
        return False, None, None, None, "nvidia_smi_unavailable"

    first_line = proc.stdout.strip().splitlines()[0]
    parts = [part.strip() for part in first_line.split(",")]
    if len(parts) < 3:
        return False, None, None, None, "nvidia_smi_unparseable"

    try:
        util = float(parts[0])
        mem_used = int(float(parts[1]))
        mem_total = int(float(parts[2]))
    except ValueError:
        return False, None, None, None, "nvidia_smi_non_numeric"

    return True, util, mem_used, mem_total, "nvidia-smi"


class ResourceMonitor:
    """Collects actual CPU/RAM telemetry via psutil and optional NVIDIA GPU metrics."""

    def collect(self, *, enable_nvidia_smi: bool = True) -> ResourceObservation:
        """Sample live system resources without fabricating unavailable GPU metrics."""
        now = datetime.now(timezone.utc)
        measured_fields: list[str] = []
        unavailable_fields: list[str] = []

        cpu_percent: float | None = None
        try:
            cpu_percent = round(float(psutil.cpu_percent(interval=0.05)), 2)
            measured_fields.append("cpu_percent")
        except Exception as exc:
            logger.warning("psutil cpu_percent failed", extra={"error_type": type(exc).__name__})
            unavailable_fields.append("cpu_percent")

        memory_used_mb: int | None = None
        memory_available_mb: int | None = None
        memory_total_mb: int | None = None
        try:
            vm = psutil.virtual_memory()
            memory_used_mb = int(vm.used // _MIB)
            memory_available_mb = int(vm.available // _MIB)
            memory_total_mb = int(vm.total // _MIB)
            measured_fields.extend(["memory_used_mb", "memory_available_mb", "memory_total_mb"])
        except Exception as exc:
            logger.warning("psutil virtual_memory failed", extra={"error_type": type(exc).__name__})
            unavailable_fields.extend(["memory_used_mb", "memory_available_mb", "memory_total_mb"])

        if enable_nvidia_smi:
            (
                gpu_available,
                gpu_util,
                gpu_mem_used,
                gpu_mem_total,
                gpu_reason,
            ) = _probe_nvidia_gpu()
        else:
            gpu_available, gpu_util, gpu_mem_used, gpu_mem_total, gpu_reason = (
                False,
                None,
                None,
                None,
                "disabled_by_config",
            )

        if gpu_available:
            measured_fields.extend(
                ["gpu_utilization_percent", "gpu_memory_used_mb", "gpu_memory_total_mb"]
            )
        else:
            unavailable_fields.extend(
                ["gpu_utilization_percent", "gpu_memory_used_mb", "gpu_memory_total_mb"]
            )

        source: dict[str, Any] = {
            "cpu": "psutil" if cpu_percent is not None else "unavailable",
            "memory": "psutil" if memory_available_mb is not None else "unavailable",
            "gpu": gpu_reason,
            "measured_fields": measured_fields,
            "unavailable_fields": unavailable_fields,
        }

        return ResourceObservation(
            captured_at=now,
            cpu_percent=cpu_percent,
            memory_used_mb=memory_used_mb,
            memory_available_mb=memory_available_mb,
            memory_total_mb=memory_total_mb,
            gpu_available=gpu_available,
            gpu_utilization_percent=gpu_util,
            gpu_memory_used_mb=gpu_mem_used,
            gpu_memory_total_mb=gpu_mem_total,
            source=source,
        )

    def collect_and_persist(
        self,
        db: Session,
        settings: Settings,
        *,
        force_persist: bool = False,
    ) -> tuple[ResourceObservation, ResourceSnapshot | None, bool]:
        """Collect fresh telemetry and persist to PostgreSQL respecting sampling interval."""
        observation = self.collect(enable_nvidia_smi=settings.enable_nvidia_smi)
        repo = ResourceSnapshotRepository(db)
        latest = repo.get_latest()

        should_persist = force_persist or latest is None
        if not should_persist and latest is not None:
            latest_ts = latest.captured_at
            if latest_ts.tzinfo is None:
                latest_ts = latest_ts.replace(tzinfo=timezone.utc)
            elapsed = (observation.captured_at - latest_ts).total_seconds()
            should_persist = elapsed >= settings.resource_snapshot_interval_seconds

        if not should_persist:
            return observation, latest, False

        saved = repo.create(
            cpu_percent=observation.cpu_percent,
            memory_used_mb=observation.memory_used_mb,
            memory_available_mb=observation.memory_available_mb,
            gpu_available=observation.gpu_available,
            gpu_utilization_percent=observation.gpu_utilization_percent,
            gpu_memory_used_mb=observation.gpu_memory_used_mb,
            gpu_memory_total_mb=observation.gpu_memory_total_mb,
            source=observation.source,
        )
        db.commit()
        return observation, saved, True
