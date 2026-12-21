"""Host and Docker container resource utilization sampling for benchmarks."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
import platform
import shutil
import subprocess
from typing import Any, AsyncIterator

import psutil
from pydantic import BaseModel

from app.monitoring.resources import ResourceMonitor


class ResourceSamplePoint(BaseModel):
    """Single point-in-time host resource measurement."""

    captured_at: str
    cpu_percent: float | None
    memory_used_mb: int | None
    memory_available_mb: int | None
    memory_total_mb: int | None
    gpu_available: bool
    gpu_utilization_percent: float | None
    gpu_memory_used_mb: int | None
    gpu_memory_total_mb: int | None


class ResourcePhaseSummary(BaseModel):
    """Aggregated resource measurements over an idle or active benchmark window."""

    phase: str
    measurement_scope: str = "host_psutil"
    sample_count: int
    duration_seconds: float
    cpu_avg_percent: float | None = None
    cpu_peak_percent: float | None = None
    memory_used_avg_mb: float | None = None
    memory_used_peak_mb: int | None = None
    memory_available_min_mb: int | None = None
    memory_total_mb: int | None = None
    gpu_available: bool = False
    gpu_status_reason: str = "unavailable"
    gpu_utilization_avg_percent: float | None = None
    gpu_memory_used_peak_mb: int | None = None
    gpu_memory_total_mb: int | None = None


class ContainerResourceSnapshot(BaseModel):
    """Container-level resource snapshot parsed from `docker stats --no-stream`."""

    name: str
    cpu_percent: str
    mem_usage: str
    mem_percent: str
    net_io: str | None = None
    pids: str | None = None


class EnvironmentMetadata(BaseModel):
    """Reproducible hardware and runtime environment summary."""

    captured_at: str
    os: str
    platform_release: str
    machine: str
    python_version: str
    cpu_count_logical: int | None
    cpu_count_physical: int | None
    host_ram_total_mb: int | None
    docker_stats_available: bool
    docker_stats_reason: str
    container_snapshots: list[ContainerResourceSnapshot] = []


class ResourceBenchmarkReport(BaseModel):
    """Combined idle, load, host, and container resource utilization section."""

    idle: ResourcePhaseSummary
    under_load: ResourcePhaseSummary | None = None
    cpu_delta_avg_percent: float | None = None
    memory_delta_peak_mb: int | None = None
    gpu_note: str
    container_snapshots_after: list[ContainerResourceSnapshot] = []


def collect_docker_container_stats(
    prefix: str = "intelliroute-",
) -> tuple[bool, str, list[ContainerResourceSnapshot]]:
    """Query `docker stats --no-stream` if the Docker CLI is available and responsive."""
    binary = shutil.which("docker")
    if not binary:
        return False, "docker_cli_not_found", []

    try:
        proc = subprocess.run(
            [binary, "stats", "--no-stream", "--format", "{{json .}}"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"docker_stats_error:{type(exc).__name__}", []

    if proc.returncode != 0:
        return False, "docker_engine_unavailable", []

    snapshots: list[ContainerResourceSnapshot] = []
    for line in proc.stdout.strip().splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        name = str(item.get("Name", ""))
        if prefix and not name.startswith(prefix):
            continue
        snapshots.append(
            ContainerResourceSnapshot(
                name=name,
                cpu_percent=str(item.get("CPUPerc", "N/A")),
                mem_usage=str(item.get("MemUsage", "N/A")),
                mem_percent=str(item.get("MemPerc", "N/A")),
                net_io=str(item.get("NetIO", "N/A")) if item.get("NetIO") is not None else None,
                pids=str(item.get("PIDs", "N/A")) if item.get("PIDs") is not None else None,
            )
        )

    if not snapshots:
        return True, "no_matching_containers", []
    return True, "docker_stats_ok", sorted(snapshots, key=lambda s: s.name)


def capture_environment_metadata(*, include_docker_stats: bool = True) -> EnvironmentMetadata:
    """Collect host OS, CPU, RAM, Python, and optional Docker container snapshots."""
    vm = psutil.virtual_memory()
    docker_ok = False
    docker_reason = "disabled"
    containers: list[ContainerResourceSnapshot] = []
    if include_docker_stats:
        docker_ok, docker_reason, containers = collect_docker_container_stats()

    return EnvironmentMetadata(
        captured_at=datetime.now(timezone.utc).isoformat(),
        os=platform.system(),
        platform_release=platform.release(),
        machine=platform.machine(),
        python_version=platform.python_version(),
        cpu_count_logical=os.cpu_count(),
        cpu_count_physical=psutil.cpu_count(logical=False),
        host_ram_total_mb=int(vm.total // (1024 * 1024)),
        docker_stats_available=docker_ok,
        docker_stats_reason=docker_reason,
        container_snapshots=containers,
    )


def summarize_samples(
    phase: str,
    samples: list[ResourceSamplePoint],
    *,
    duration_seconds: float,
    gpu_status_reason: str,
) -> ResourcePhaseSummary:
    """Aggregate host resource points into summary statistics without fabricating missing fields."""
    if not samples:
        return ResourcePhaseSummary(
            phase=phase,
            sample_count=0,
            duration_seconds=round(duration_seconds, 3),
            gpu_available=False,
            gpu_status_reason=gpu_status_reason,
        )

    cpu_vals = [s.cpu_percent for s in samples if s.cpu_percent is not None]
    mem_used = [s.memory_used_mb for s in samples if s.memory_used_mb is not None]
    mem_avail = [s.memory_available_mb for s in samples if s.memory_available_mb is not None]
    mem_total = next((s.memory_total_mb for s in samples if s.memory_total_mb is not None), None)

    gpu_any = any(s.gpu_available for s in samples)
    gpu_utils = [
        s.gpu_utilization_percent
        for s in samples
        if s.gpu_available and s.gpu_utilization_percent is not None
    ]
    gpu_mem_used = [
        s.gpu_memory_used_mb
        for s in samples
        if s.gpu_available and s.gpu_memory_used_mb is not None
    ]
    gpu_mem_total = next(
        (s.gpu_memory_total_mb for s in samples if s.gpu_available and s.gpu_memory_total_mb is not None),
        None,
    )

    return ResourcePhaseSummary(
        phase=phase,
        sample_count=len(samples),
        duration_seconds=round(duration_seconds, 3),
        cpu_avg_percent=round(sum(cpu_vals) / len(cpu_vals), 2) if cpu_vals else None,
        cpu_peak_percent=round(max(cpu_vals), 2) if cpu_vals else None,
        memory_used_avg_mb=round(sum(mem_used) / len(mem_used), 1) if mem_used else None,
        memory_used_peak_mb=max(mem_used) if mem_used else None,
        memory_available_min_mb=min(mem_avail) if mem_avail else None,
        memory_total_mb=mem_total,
        gpu_available=gpu_any,
        gpu_status_reason="nvidia-smi" if gpu_any else gpu_status_reason,
        gpu_utilization_avg_percent=(
            round(sum(gpu_utils) / len(gpu_utils), 2) if gpu_utils else None
        ),
        gpu_memory_used_peak_mb=max(gpu_mem_used) if gpu_mem_used else None,
        gpu_memory_total_mb=gpu_mem_total,
    )


@dataclass
class _SamplerState:
    samples: list[ResourceSamplePoint] = field(default_factory=list)
    gpu_reason: str = "unavailable"
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)


class AsyncResourceSampler:
    """Async background sampler capturing host CPU, RAM, and optional GPU telemetry."""

    def __init__(
        self,
        *,
        phase: str,
        interval_seconds: float = 0.4,
        enable_nvidia_smi: bool = True,
        monitor: ResourceMonitor | None = None,
    ) -> None:
        self._phase = phase
        self._interval = max(0.1, interval_seconds)
        self._enable_nvidia_smi = enable_nvidia_smi
        self._monitor = monitor or ResourceMonitor()
        self._state = _SamplerState()
        self._task: asyncio.Task[None] | None = None
        self._started_at: float = 0.0

    def _collect_once(self) -> ResourceSamplePoint:
        obs = self._monitor.collect(enable_nvidia_smi=self._enable_nvidia_smi)
        self._state.gpu_reason = str(obs.source.get("gpu", "unavailable"))
        return ResourceSamplePoint(
            captured_at=obs.captured_at.isoformat(),
            cpu_percent=obs.cpu_percent,
            memory_used_mb=obs.memory_used_mb,
            memory_available_mb=obs.memory_available_mb,
            memory_total_mb=obs.memory_total_mb,
            gpu_available=obs.gpu_available,
            gpu_utilization_percent=obs.gpu_utilization_percent,
            gpu_memory_used_mb=obs.gpu_memory_used_mb,
            gpu_memory_total_mb=obs.gpu_memory_total_mb,
        )

    async def _loop(self) -> None:
        while not self._state.stop_event.is_set():
            point = await asyncio.to_thread(self._collect_once)
            self._state.samples.append(point)
            try:
                await asyncio.wait_for(self._state.stop_event.wait(), timeout=self._interval)
            except TimeoutError:
                pass

    @asynccontextmanager
    async def capture(self) -> AsyncIterator[list[ResourceSamplePoint]]:
        loop = asyncio.get_running_loop()
        self._started_at = loop.time()
        # Capture immediate initial sample so short runs always have >= 1 point
        self._state.samples.append(await asyncio.to_thread(self._collect_once))
        self._task = asyncio.create_task(self._loop())
        try:
            yield self._state.samples
        finally:
            self._state.stop_event.set()
            if self._task is not None:
                await self._task

    def summary(self) -> ResourcePhaseSummary:
        elapsed = max(0.0, asyncio.get_running_loop().time() - self._started_at)
        return summarize_samples(
            self._phase,
            self._state.samples,
            duration_seconds=elapsed,
            gpu_status_reason=self._state.gpu_reason,
        )


async def sample_idle_baseline(
    *,
    duration_seconds: float = 1.2,
    interval_seconds: float = 0.4,
    enable_nvidia_smi: bool = True,
    monitor: ResourceMonitor | None = None,
) -> ResourcePhaseSummary:
    """Measure host resource usage under idle conditions before load begins."""
    sampler = AsyncResourceSampler(
        phase="idle",
        interval_seconds=interval_seconds,
        enable_nvidia_smi=enable_nvidia_smi,
        monitor=monitor,
    )
    async with sampler.capture():
        await asyncio.sleep(max(0.1, duration_seconds))
    return sampler.summary()


def build_resource_comparison(
    idle: ResourcePhaseSummary,
    under_load: ResourcePhaseSummary | None,
    *,
    include_docker_stats: bool = True,
) -> ResourceBenchmarkReport:
    """Compare idle vs under-load measurements and attach Docker container snapshot if available."""
    cpu_delta: float | None = None
    mem_delta: int | None = None
    if under_load is not None:
        if idle.cpu_avg_percent is not None and under_load.cpu_avg_percent is not None:
            cpu_delta = round(under_load.cpu_avg_percent - idle.cpu_avg_percent, 2)
        if idle.memory_used_peak_mb is not None and under_load.memory_used_peak_mb is not None:
            mem_delta = under_load.memory_used_peak_mb - idle.memory_used_peak_mb

    containers: list[ContainerResourceSnapshot] = []
    if include_docker_stats:
        _, _, containers = collect_docker_container_stats()

    active_gpu = under_load.gpu_available if under_load is not None else idle.gpu_available
    gpu_reason = (
        under_load.gpu_status_reason if under_load is not None else idle.gpu_status_reason
    )
    gpu_note = (
        f"NVIDIA GPU telemetry measured via {gpu_reason}."
        if active_gpu
        else f"GPU telemetry unavailable ({gpu_reason}); unavailable metrics are left null, never zero."
    )

    return ResourceBenchmarkReport(
        idle=idle,
        under_load=under_load,
        cpu_delta_avg_percent=cpu_delta,
        memory_delta_peak_mb=mem_delta,
        gpu_note=gpu_note,
        container_snapshots_after=containers,
    )


def describe_measurements(data: dict[str, Any]) -> str:
    """Short helper formatting measurement scope for logs."""
    return f"scope={data.get('measurement_scope', 'host_psutil')}"
