"""Throughput benchmarking under bounded concurrent load."""

import asyncio
import time
from typing import Any

import httpx
from pydantic import BaseModel

from benchmarks.config import BenchmarkConfig
from benchmarks.latency import LatencyStats, RequestTimingSample, compute_latency_stats, execute_timed_chat_request
from benchmarks.resources import AsyncResourceSampler, ResourcePhaseSummary


class ThroughputBenchmarkResult(BaseModel):
    """Throughput and load-latency metrics across a bounded request batch."""

    mode: str
    target_url: str
    requested_model: str
    total_requests: int
    concurrency: int
    successful_requests: int
    failed_requests: int
    success_rate_percent: float
    duration_seconds: float
    requests_per_second: float
    status_code_counts: dict[str, int]
    end_to_end_latency: LatencyStats
    provider_generation_latency: LatencyStats
    resource_summary: ResourcePhaseSummary | None = None


async def run_throughput_benchmark(
    config: BenchmarkConfig,
    *,
    requested_model: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    mode: str = "live",
    sample_resources: bool = True,
) -> ThroughputBenchmarkResult:
    """Execute bounded concurrent requests and measure RPS and response latencies."""
    target_model = requested_model or config.routing_model
    total_requests = config.throughput_requests
    concurrency = min(config.throughput_concurrency, total_requests)
    semaphore = asyncio.Semaphore(concurrency)

    timeout = httpx.Timeout(timeout=config.request_timeout_seconds, connect=5.0)
    client_kwargs: dict[str, Any] = {
        "base_url": config.target_base_url.rstrip("/"),
        "timeout": timeout,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    async def _worker(client: httpx.AsyncClient, idx: int) -> RequestTimingSample:
        async with semaphore:
            return await execute_timed_chat_request(
                client,
                request_index=idx,
                model=target_model,
                prompt_text=config.prompt_text,
                temperature=config.temperature,
                max_tokens=config.max_tokens,
                metadata={"benchmark_suite": "throughput"},
            )

    resource_summary: ResourcePhaseSummary | None = None
    samples: list[RequestTimingSample] = []

    async with httpx.AsyncClient(**client_kwargs) as client:
        if sample_resources:
            sampler = AsyncResourceSampler(
                phase="throughput_load",
                interval_seconds=config.resource_sample_interval_seconds,
                enable_nvidia_smi=config.enable_nvidia_smi,
            )
            async with sampler.capture():
                started = time.perf_counter()
                samples = await asyncio.gather(
                    *(_worker(client, idx + 1) for idx in range(total_requests))
                )
                elapsed_s = max(0.001, time.perf_counter() - started)
            resource_summary = sampler.summary()
        else:
            started = time.perf_counter()
            samples = await asyncio.gather(
                *(_worker(client, idx + 1) for idx in range(total_requests))
            )
            elapsed_s = max(0.001, time.perf_counter() - started)

    succeeded = [s for s in samples if s.succeeded]
    status_counts: dict[str, int] = {}
    for s in samples:
        key = str(s.status_code)
        status_counts[key] = status_counts.get(key, 0) + 1

    e2e_vals = [s.end_to_end_ms for s in samples]
    gen_vals = [
        s.provider_generation_ms
        for s in succeeded
        if s.provider_generation_ms is not None
    ]

    return ThroughputBenchmarkResult(
        mode=mode,
        target_url=config.target_base_url,
        requested_model=target_model,
        total_requests=total_requests,
        concurrency=concurrency,
        successful_requests=len(succeeded),
        failed_requests=total_requests - len(succeeded),
        success_rate_percent=round((len(succeeded) / total_requests) * 100.0, 2),
        duration_seconds=round(elapsed_s, 3),
        requests_per_second=round(total_requests / elapsed_s, 3),
        status_code_counts=status_counts,
        end_to_end_latency=compute_latency_stats(e2e_vals),
        provider_generation_latency=compute_latency_stats(gen_vals),
        resource_summary=resource_summary,
    )
