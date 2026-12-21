"""Tests for benchmark statistics, resource aggregation, and JSON/Markdown reporting."""

from pathlib import Path

from benchmarks.config import BenchmarkConfig
from benchmarks.latency import compute_latency_stats
from benchmarks.report import build_and_save_report
from benchmarks.resources import (
    EnvironmentMetadata,
    ResourceSamplePoint,
    build_resource_comparison,
    summarize_samples,
)


def test_latency_percentiles_and_empty_series() -> None:
    empty = compute_latency_stats([])
    assert empty.count == 0
    assert empty.avg_ms is None
    assert empty.p50_ms is None

    stats = compute_latency_stats([10.0, 20.0, 30.0, 40.0, 100.0])
    assert stats.count == 5
    assert stats.min_ms == 10.0
    assert stats.max_ms == 100.0
    assert stats.avg_ms == 40.0
    assert stats.p50_ms == 30.0
    assert stats.p95_ms == 88.0
    assert stats.p99_ms == 97.6


def test_resource_summary_keeps_unavailable_gpu_null() -> None:
    points = [
        ResourceSamplePoint(
            captured_at="2026-12-21T00:00:00+00:00",
            cpu_percent=12.5,
            memory_used_mb=6000,
            memory_available_mb=10000,
            memory_total_mb=16000,
            gpu_available=False,
            gpu_utilization_percent=None,
            gpu_memory_used_mb=None,
            gpu_memory_total_mb=None,
        ),
        ResourceSamplePoint(
            captured_at="2026-12-21T00:00:01+00:00",
            cpu_percent=27.5,
            memory_used_mb=6400,
            memory_available_mb=9600,
            memory_total_mb=16000,
            gpu_available=False,
            gpu_utilization_percent=None,
            gpu_memory_used_mb=None,
            gpu_memory_total_mb=None,
        ),
    ]
    idle = summarize_samples(
        "idle",
        points,
        duration_seconds=1.0,
        gpu_status_reason="nvidia_smi_not_found",
    )
    assert idle.cpu_avg_percent == 20.0
    assert idle.cpu_peak_percent == 27.5
    assert idle.memory_used_peak_mb == 6400
    assert idle.gpu_available is False
    assert idle.gpu_utilization_avg_percent is None
    assert idle.gpu_memory_used_peak_mb is None


def test_build_and_save_report_writes_json_and_markdown(tmp_path: Path) -> None:
    cfg = BenchmarkConfig(output_dir=tmp_path, latency_requests=2)
    env = EnvironmentMetadata(
        captured_at="2026-12-21T00:00:00+00:00",
        os="Windows",
        platform_release="11",
        machine="AMD64",
        python_version="3.12.10",
        cpu_count_logical=12,
        cpu_count_physical=6,
        host_ram_total_mb=15564,
        docker_stats_available=False,
        docker_stats_reason="disabled_in_unit_test",
    )
    idle = summarize_samples("idle", [], duration_seconds=0.5, gpu_status_reason="unavailable")
    res_report = build_resource_comparison(idle, None, include_docker_stats=False)

    report, json_path, md_path = build_and_save_report(
        suite_name="unit_test",
        mode="controlled",
        config=cfg,
        environment=env,
        resources=res_report,
        run_id="bench_unit_test_sample",
    )

    assert report.status == "completed"
    assert report.latency is None
    assert json_path.is_file()
    assert md_path.is_file()
    assert "bench_unit_test_sample" in json_path.read_text(encoding="utf-8")
    assert "# IntelliRoute Benchmark Report" in md_path.read_text(encoding="utf-8")
