"""CLI entrypoint for running reproducible IntelliRoute benchmark suites."""

import argparse
import asyncio
from pathlib import Path
import sys

from benchmarks.concurrency import run_concurrency_benchmark
from benchmarks.config import BenchmarkConfig, default_reports_dir
from benchmarks.latency import run_api_correctness_benchmark, run_latency_benchmark
from benchmarks.reliability import run_reliability_benchmark
from benchmarks.report import build_and_save_report
from benchmarks.resources import (
    AsyncResourceSampler,
    build_resource_comparison,
    capture_environment_metadata,
    sample_idle_baseline,
)
from benchmarks.routing import run_routing_evaluation
from benchmarks.throughput import run_throughput_benchmark


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="IntelliRoute Phase 8 Benchmark Runner")
    parser.add_argument(
        "--suite",
        choices=["all", "live", "controlled", "correctness", "latency", "throughput", "concurrency", "reliability", "routing"],
        default="controlled",
        help="Benchmark suite to execute (default: controlled).",
    )
    parser.add_argument("--base-url", default="http://localhost:8000/api/v1")
    parser.add_argument("--model", default="llama3.2:1b")
    parser.add_argument("--max-tokens", type=int, default=24)
    parser.add_argument("--latency-requests", type=int, default=3)
    parser.add_argument("--throughput-requests", type=int, default=4)
    parser.add_argument("--throughput-concurrency", type=int, default=2)
    parser.add_argument("--concurrency-levels", default="1,2,4")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--output-dir", default=str(default_reports_dir()))
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--no-docker-stats", action="store_true")
    return parser.parse_args(argv)


async def _run_suite(args: argparse.Namespace) -> int:
    levels = [int(x.strip()) for x in args.concurrency_levels.split(",") if x.strip()]
    config = BenchmarkConfig(
        target_base_url=args.base_url,
        model=args.model,
        max_tokens=args.max_tokens,
        latency_requests=args.latency_requests,
        throughput_requests=args.throughput_requests,
        throughput_concurrency=args.throughput_concurrency,
        concurrency_levels=levels or [1, 2, 4],
        request_timeout_seconds=args.timeout,
        output_dir=Path(args.output_dir),
        include_docker_stats=not args.no_docker_stats,
    )

    suite = args.suite
    run_live = suite in {"all", "live", "correctness", "latency", "throughput", "concurrency"}
    mode = "mixed" if suite == "all" else ("live" if run_live else "controlled")

    env = capture_environment_metadata(include_docker_stats=config.include_docker_stats)
    idle_summary = await sample_idle_baseline(
        duration_seconds=config.idle_sample_duration_seconds,
        interval_seconds=config.resource_sample_interval_seconds,
        enable_nvidia_smi=config.enable_nvidia_smi,
    )

    correctness_res = None
    latency_res = None
    throughput_res = None
    concurrency_res = None
    reliability_res = None
    routing_res = None
    load_summary = None

    if run_live:
        load_sampler = AsyncResourceSampler(
            phase="under_load",
            interval_seconds=config.resource_sample_interval_seconds,
            enable_nvidia_smi=config.enable_nvidia_smi,
        )
        async with load_sampler.capture():
            if suite in {"all", "live", "correctness"}:
                correctness_res = await run_api_correctness_benchmark(config, mode="live")
            if suite in {"all", "live", "latency"}:
                latency_res = await run_latency_benchmark(config, requested_model=config.model, mode="live")
            if suite in {"all", "live", "throughput"}:
                throughput_res = await run_throughput_benchmark(
                    config,
                    requested_model=config.routing_model,
                    mode="live",
                    sample_resources=False,
                )
            if suite in {"all", "live", "concurrency"}:
                concurrency_res = await run_concurrency_benchmark(
                    config,
                    requested_model=config.routing_model,
                    mode="live",
                    sample_resources=False,
                )
        load_summary = load_sampler.summary()

    if suite in {"all", "controlled", "reliability"}:
        reliability_res = await run_reliability_benchmark()

    if suite in {"all", "controlled", "routing", "live"}:
        routing_res = await run_routing_evaluation(
            include_live=(suite in {"all", "live"}),
            base_url=config.target_base_url,
            timeout_seconds=config.request_timeout_seconds,
            max_tokens=min(16, config.max_tokens),
        )

    resources_res = build_resource_comparison(
        idle_summary,
        load_summary,
        include_docker_stats=config.include_docker_stats,
    )

    report, json_path, md_path = build_and_save_report(
        suite_name=suite,
        mode=mode,
        config=config,
        environment=env,
        api_correctness=correctness_res,
        latency=latency_res,
        throughput=throughput_res,
        concurrency=concurrency_res,
        reliability=reliability_res,
        routing_evaluation=routing_res,
        resources=resources_res,
        run_id=args.run_id,
    )

    print(f"Benchmark run complete: run_id={report.run_id} status={report.status}")
    print(f"JSON report:     {json_path}")
    print(f"Markdown report: {md_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    return asyncio.run(_run_suite(args))


if __name__ == "__main__":
    sys.exit(main())
