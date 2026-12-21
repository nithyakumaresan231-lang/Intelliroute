"""Reproducible JSON and Markdown benchmark report schemas and writers."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from benchmarks.concurrency import ConcurrencyBenchmarkResult
from benchmarks.config import BenchmarkConfig
from benchmarks.latency import ApiCorrectnessResult, LatencyBenchmarkResult
from benchmarks.reliability import ReliabilityBenchmarkResult
from benchmarks.resources import EnvironmentMetadata, ResourceBenchmarkReport
from benchmarks.routing import RoutingEvaluationResult
from benchmarks.throughput import ThroughputBenchmarkResult


class BenchmarkSummaryMetrics(BaseModel):
    """Top-level headline summary derived strictly from completed suites."""

    total_requests_executed: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    overall_success_rate_percent: float | None = None
    e2e_avg_ms: float | None = None
    e2e_p50_ms: float | None = None
    e2e_p95_ms: float | None = None
    e2e_p99_ms: float | None = None
    provider_gen_p50_ms: float | None = None
    throughput_rps: float | None = None


class BenchmarkRunSummary(BaseModel):
    """Lightweight metadata entry for listing saved benchmark reports."""

    run_id: str
    generated_at: str
    suite_name: str
    mode: str
    status: Literal["completed", "partial", "failed"]
    target_url: str
    model: str
    summary: BenchmarkSummaryMetrics


class BenchmarkReport(BaseModel):
    """Complete reproducible Phase 8 benchmark report."""

    run_id: str
    generated_at: str
    suite_name: str
    mode: Literal["live", "controlled", "mixed"]
    status: Literal["completed", "partial", "failed"]
    environment: EnvironmentMetadata
    target_config: dict[str, object]
    summary: BenchmarkSummaryMetrics
    api_correctness: ApiCorrectnessResult | None = None
    latency: LatencyBenchmarkResult | None = None
    throughput: ThroughputBenchmarkResult | None = None
    concurrency: ConcurrencyBenchmarkResult | None = None
    reliability: ReliabilityBenchmarkResult | None = None
    routing_evaluation: RoutingEvaluationResult | None = None
    resources: ResourceBenchmarkReport | None = None
    limitations: list[str] = []


def compute_summary_metrics(
    *,
    latency: LatencyBenchmarkResult | None,
    throughput: ThroughputBenchmarkResult | None,
    concurrency: ConcurrencyBenchmarkResult | None,
) -> BenchmarkSummaryMetrics:
    """Aggregate real request totals and primary percentiles without inventing numbers."""
    total = 0
    succeeded = 0
    if latency is not None:
        total += latency.total_requests
        succeeded += latency.successful_requests
    if throughput is not None:
        total += throughput.total_requests
        succeeded += throughput.successful_requests
    if concurrency is not None:
        for lvl in concurrency.levels:
            total += lvl.total_requests
            succeeded += lvl.successful_requests

    failed = max(0, total - succeeded)
    rate = round((succeeded / total) * 100.0, 2) if total > 0 else None

    return BenchmarkSummaryMetrics(
        total_requests_executed=total,
        successful_requests=succeeded,
        failed_requests=failed,
        overall_success_rate_percent=rate,
        e2e_avg_ms=latency.end_to_end.avg_ms if latency else (throughput.end_to_end_latency.avg_ms if throughput else None),
        e2e_p50_ms=latency.end_to_end.p50_ms if latency else (throughput.end_to_end_latency.p50_ms if throughput else None),
        e2e_p95_ms=latency.end_to_end.p95_ms if latency else (throughput.end_to_end_latency.p95_ms if throughput else None),
        e2e_p99_ms=latency.end_to_end.p99_ms if latency else (throughput.end_to_end_latency.p99_ms if throughput else None),
        provider_gen_p50_ms=latency.provider_generation.p50_ms if latency else None,
        throughput_rps=throughput.requests_per_second if throughput else None,
    )


def render_markdown_report(report: BenchmarkReport) -> str:
    """Render a clean human-readable Markdown benchmark report."""
    lines: list[str] = [
        f"# IntelliRoute Benchmark Report — `{report.run_id}`",
        "",
        f"- **Generated (UTC):** {report.generated_at}",
        f"- **Suite:** `{report.suite_name}` (`mode={report.mode}`, `status={report.status}`)",
        f"- **Target URL:** `{report.target_config.get('target_base_url')}` | **Model:** `{report.target_config.get('model')}`",
        f"- **Host:** {report.environment.os} {report.environment.platform_release} ({report.environment.machine}), "
        f"Python {report.environment.python_version}, "
        f"CPU={report.environment.cpu_count_logical} logical / {report.environment.cpu_count_physical} physical, "
        f"RAM={report.environment.host_ram_total_mb} MB",
        "",
        "## Executive Summary",
        "",
        f"- Total load requests executed: **{report.summary.total_requests_executed}** "
        f"(succeeded={report.summary.successful_requests}, failed={report.summary.failed_requests}, "
        f"success_rate={report.summary.overall_success_rate_percent}%)",
        f"- End-to-End Latency: avg={report.summary.e2e_avg_ms} ms, P50={report.summary.e2e_p50_ms} ms, "
        f"P95={report.summary.e2e_p95_ms} ms, P99={report.summary.e2e_p99_ms} ms",
        f"- Throughput: {report.summary.throughput_rps} req/s",
        "",
    ]

    if report.api_correctness:
        c = report.api_correctness
        lines.extend(
            [
                f"## A. API Correctness (`{c.passed_checks}/{c.total_checks}` passed, mode=`{c.mode}`)",
                "",
                "| Check | Status | HTTP | Detail |",
                "| --- | --- | --- | --- |",
            ]
        )
        for item in c.checks:
            lines.append(
                f"| `{item.name}` | {'PASS' if item.passed else 'FAIL'} | {item.status_code or '-'} | {item.detail} |"
            )
        lines.append("")

    if report.latency:
        lat = report.latency
        lines.extend(
            [
                f"## B. Latency Benchmark (`{lat.successful_requests}/{lat.total_requests}` succeeded, model=`{lat.requested_model}`)",
                "",
                "| Metric Scope | Min (ms) | Avg (ms) | P50 (ms) | P95 (ms) | P99 (ms) | Max (ms) |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for label, s in (
            ("End-to-End Gateway", lat.end_to_end),
            ("Model Generation (Provider)", lat.provider_generation),
            ("Gateway Overhead", lat.gateway_overhead),
        ):
            lines.append(
                f"| {label} | {s.min_ms} | {s.avg_ms} | {s.p50_ms} | {s.p95_ms} | {s.p99_ms} | {s.max_ms} |"
            )
        lines.append("")

    if report.throughput:
        t = report.throughput
        lines.extend(
            [
                "## C. Throughput Benchmark",
                "",
                f"- Requests: **{t.total_requests}** at concurrency **{t.concurrency}** over **{t.duration_seconds}s**",
                f"- Throughput: **{t.requests_per_second} req/s** | Success Rate: **{t.success_rate_percent}%** "
                f"| Avg E2E: **{t.end_to_end_latency.avg_ms} ms**",
                "",
            ]
        )

    if report.concurrency:
        lines.extend(
            [
                "## D. Concurrency Evaluation",
                "",
                "| Requested Concurrency | Total | Succeeded | Rejected (429/503) | Timeouts | Max Observed | RPS | P95 (ms) | Note |",
                "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for lvl in report.concurrency.levels:
            lines.append(
                f"| {lvl.requested_concurrency} | {lvl.total_requests} | {lvl.successful_requests} | "
                f"{lvl.rejected_requests} | {lvl.timeout_count} | {lvl.max_observed_concurrency} | "
                f"{lvl.requests_per_second} | {lvl.end_to_end_latency.p95_ms} | {lvl.behavior_note} |"
            )
        lines.append("")

    if report.reliability:
        rel = report.reliability
        lines.extend(
            [
                f"## E. Reliability Evaluation (`{rel.passed_scenarios}/{rel.total_scenarios}` passed, `{rel.mode}`)",
                "",
                "| Scenario | Result | Duration (ms) | Detail |",
                "| --- | --- | ---: | --- |",
            ]
        )
        for s in rel.scenarios:
            lines.append(
                f"| `{s.scenario}` | {'PASS' if s.passed else 'FAIL'} | {s.duration_ms} | {s.detail} |"
            )
        lines.append("")

    if report.resources:
        r = report.resources
        lines.extend(
            [
                "## F. Resource Utilization",
                "",
                f"- **Idle Host (`psutil`)**: CPU avg={r.idle.cpu_avg_percent}%, peak={r.idle.cpu_peak_percent}% | "
                f"RAM avg={r.idle.memory_used_avg_mb} MB, peak={r.idle.memory_used_peak_mb} MB",
            ]
        )
        if r.under_load:
            lines.append(
                f"- **Under Load Host (`psutil`)**: CPU avg={r.under_load.cpu_avg_percent}%, "
                f"peak={r.under_load.cpu_peak_percent}% | RAM avg={r.under_load.memory_used_avg_mb} MB, "
                f"peak={r.under_load.memory_used_peak_mb} MB (delta CPU avg={r.cpu_delta_avg_percent}%, "
                f"RAM peak delta={r.memory_delta_peak_mb} MB)"
            )
        lines.append(f"- **GPU Telemetry**: {r.gpu_note}")
        if r.container_snapshots_after:
            lines.extend(
                [
                    "",
                    "### Docker Container Snapshots (`docker stats --no-stream`)",
                    "",
                    "| Container | CPU % | Mem Usage | Mem % |",
                    "| --- | ---: | --- | ---: |",
                ]
            )
            for c in r.container_snapshots_after:
                lines.append(f"| `{c.name}` | {c.cpu_percent} | `{c.mem_usage}` | {c.mem_percent} |")
        lines.append("")

    if report.routing_evaluation:
        reval = report.routing_evaluation
        lines.extend(
            [
                f"## G. Routing Policy Evaluation (`{reval.synthetic_passed}/{reval.synthetic_total}` synthetic passed)",
                "",
                "> [!NOTE] All multi-model scenarios below use synthetic fixtures (`SYNTHETIC_MULTI_MODEL_SIMULATION`), "
                f"distinct from live Ollama runs. {reval.live_limitation_note}",
                "",
            ]
        )
        for sc in reval.synthetic_scenarios:
            lines.append(f"- **{sc.title}** (`{sc.simulation_label}`): {'PASS' if sc.passed else 'FAIL'} — {sc.assertion_summary}")
        if reval.live_runs:
            lines.extend(
                [
                    "",
                    "### Live Single-Model Policy Runs",
                    "",
                    "| Policy | HTTP | Selected Model | Latency (ms) |",
                    "| --- | ---: | --- | ---: |",
                ]
            )
            for lr in reval.live_runs:
                lines.append(f"| `{lr.policy}` | {lr.status_code} | `{lr.selected_model}` | {lr.latency_ms} |")
        lines.append("")

    if report.limitations:
        lines.extend(["## Limitations & Methodology Notes", ""])
        for item in report.limitations:
            lines.append(f"- {item}")
        lines.append("")

    return "\n".join(lines)


def build_and_save_report(
    *,
    suite_name: str,
    mode: Literal["live", "controlled", "mixed"],
    config: BenchmarkConfig,
    environment,
    api_correctness: ApiCorrectnessResult | None = None,
    latency: LatencyBenchmarkResult | None = None,
    throughput: ThroughputBenchmarkResult | None = None,
    concurrency: ConcurrencyBenchmarkResult | None = None,
    reliability: ReliabilityBenchmarkResult | None = None,
    routing_evaluation: RoutingEvaluationResult | None = None,
    resources: ResourceBenchmarkReport | None = None,
    limitations: list[str] | None = None,
    run_id: str | None = None,
) -> tuple[BenchmarkReport, Path, Path]:
    """Assemble BenchmarkReport, derive summary status, and write JSON + Markdown artifacts."""
    now = datetime.now(timezone.utc)
    resolved_run_id = run_id or f"bench_{suite_name}_{now.strftime('%Y%m%dT%H%M%SZ')}"
    summary = compute_summary_metrics(
        latency=latency,
        throughput=throughput,
        concurrency=concurrency,
    )

    any_failures = False
    if api_correctness and api_correctness.failed_checks > 0:
        any_failures = True
    if reliability and reliability.failed_scenarios > 0:
        any_failures = True
    if routing_evaluation and routing_evaluation.synthetic_passed < routing_evaluation.synthetic_total:
        any_failures = True
    if summary.failed_requests > 0:
        any_failures = True

    status: Literal["completed", "partial", "failed"] = "partial" if any_failures else "completed"

    default_limitations = [
        "Benchmark reports are stored independently in benchmarks/reports/ rather than mixing benchmark metadata into analytics queries.",
        "Live Ollama runs currently operate against a single registered model (llama3.2:1b); multi-model routing differences are measured via synthetic fixtures.",
        "Locust was not installed and is omitted; native httpx.AsyncClient + asyncio provides bounded async load generation without extra dependencies.",
    ]

    report = BenchmarkReport(
        run_id=resolved_run_id,
        generated_at=now.isoformat(),
        suite_name=suite_name,
        mode=mode,
        status=status,
        environment=environment,
        target_config={
            "target_base_url": config.target_base_url,
            "model": config.model,
            "routing_model": config.routing_model,
            "max_tokens": config.max_tokens,
            "latency_requests": config.latency_requests,
            "throughput_requests": config.throughput_requests,
            "throughput_concurrency": config.throughput_concurrency,
            "concurrency_levels": list(config.concurrency_levels),
        },
        summary=summary,
        api_correctness=api_correctness,
        latency=latency,
        throughput=throughput,
        concurrency=concurrency,
        reliability=reliability,
        routing_evaluation=routing_evaluation,
        resources=resources,
        limitations=limitations or default_limitations,
    )

    out_dir = Path(config.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{resolved_run_id}.json"
    md_path = out_dir / f"{resolved_run_id}.md"
    json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return report, json_path, md_path
