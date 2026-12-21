"""Tests for the read-only /api/v1/benchmarks endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app
from benchmarks.config import BenchmarkConfig
from benchmarks.report import build_and_save_report
from benchmarks.resources import EnvironmentMetadata, build_resource_comparison, summarize_samples


def test_benchmark_api_empty_directory_reports_no_runs(tmp_path: Path) -> None:
    settings = Settings(benchmark_reports_dir=str(tmp_path))
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings

    with TestClient(app) as client:
        runs_resp = client.get("/api/v1/benchmarks/runs")
        assert runs_resp.status_code == 200
        runs_body = runs_resp.json()
        assert runs_body["execution_status"] == "no_runs"
        assert runs_body["total"] == 0
        assert runs_body["items"] == []

        latest_resp = client.get("/api/v1/benchmarks/latest")
        assert latest_resp.status_code == 200
        latest_body = latest_resp.json()
        assert latest_body["execution_status"] == "no_runs"
        assert latest_body["report"] is None


def test_benchmark_api_lists_reads_and_blocks_traversal(tmp_path: Path) -> None:
    cfg = BenchmarkConfig(output_dir=tmp_path)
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
        docker_stats_reason="disabled",
    )
    idle = summarize_samples("idle", [], duration_seconds=0.5, gpu_status_reason="unavailable")
    res_report = build_resource_comparison(idle, None, include_docker_stats=False)
    build_and_save_report(
        suite_name="controlled",
        mode="controlled",
        config=cfg,
        environment=env,
        resources=res_report,
        run_id="bench_controlled_test1",
    )

    settings = Settings(benchmark_reports_dir=str(tmp_path))
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings

    with TestClient(app) as client:
        runs_resp = client.get("/api/v1/benchmarks/runs")
        assert runs_resp.status_code == 200
        assert runs_resp.json()["execution_status"] == "completed"
        assert runs_resp.json()["total"] == 1

        detail_resp = client.get("/api/v1/benchmarks/runs/bench_controlled_test1")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["run_id"] == "bench_controlled_test1"

        missing_resp = client.get("/api/v1/benchmarks/runs/does_not_exist")
        assert missing_resp.status_code == 404

        traversal_resp = client.get("/api/v1/benchmarks/runs/..%5Csecret")
        assert traversal_resp.status_code == 400
