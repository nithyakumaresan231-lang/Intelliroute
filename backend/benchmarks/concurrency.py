"""Concurrency benchmarking under simultaneous request bursts."""

import asyncio
import time
from typing import Any

import httpx
from pydantic import BaseModel

from benchmarks.config import BenchmarkConfig
from benchmarks.latency import LatencyStats, RequestTimingSample, compute_latency_stats, execute_timed_chat_request
from benchmarks.resources import AsyncResourceSampler, ResourcePhaseSummary


class ConcurrencyLevelResult(BaseModel):
    """Measured outcomes at a single simultaneous burst concurrency level."""

    requested_concurrency: int
    total_requests: int
    successful_requests: int
    rejected_requests: int
    rate_limited_429_count: int
    concurrency_rejected_503_count: int
    timeout_count: int
    other_error_count: int
    max_observed_concurrency: int
    duration_seconds: float
    requests_per_second: float
    end_to_end_latency: LatencyStats
    status_code_counts: dict[str, int]
    limit_reached: bool
    behavior_note: str


class ConcurrencyBenchmarkResult(BaseModel):
    """Aggregated concurrency benchmark across configured concurrency levels."""

    mode: str
    target_url: str
    requested_model: str
    configured_max_in_flight: int | None = None
    levels: list[ConcurrencyLevelResult]
    resource_summary: ResourcePhaseSummary | None = None


async def run_concurrency_benchmark(
    config: BenchmarkConfig,
    *,
    requested_model: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    mode: str = "live",
    configured_max_in_flight: int | None = None,
    sample_resources: bool = True,
) -> ConcurrencyBenchmarkResult:
    """Dispatch bursts of simultaneous requests across configured concurrency levels."""
    target_model = requested_model or config.routing_model
    timeout = httpx.Timeout(timeout=config.request_timeout_seconds, connect=5.0)
    client_kwargs: dict[str, Any] = {
        "base_url": config.target_base_url.rstrip("/"),
        "timeout": timeout,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    level_results: list[ConcurrencyLevelResult] = []
    resource_summary: ResourcePhaseSummary | None = None

    async def _run_all_levels(client: httpx.AsyncClient) -> None:
        for level in config.concurrency_levels:
            burst_size = config.concurrency_requests_per_level or level
            in_flight = 0
            max_observed = 0
            lock = asyncio.Lock()

            async def _burst_call(idx: int) -> RequestTimingSample:
                nonlocal in_flight, max_observed
                async with lock:
                    in_flight += 1
                    if in_flight > max_observed:
                        max_observed = in_flight
                try:
                    return await execute_timed_chat_request(
                        client,
                        request_index=idx,
                        model=target_model,
                        prompt_text=config.prompt_text,
                        temperature=config.temperature,
                        max_tokens=config.max_tokens,
                        metadata={
                            "benchmark_suite": "concurrency",
                            "concurrency_level": level,
                        },
                    )
                finally:
                    async with lock:
                        in_flight = max(0, in_flight - 1)

            sem = asyncio.Semaphore(level)

            async def _bounded_call(idx: int) -> RequestTimingSample:
                async with sem:
                    return await _burst_call(idx)

            started = time.perf_counter()
            samples = await asyncio.gather(
                *(_bounded_call(i + 1) for i in range(burst_size))
            )
            elapsed_s = max(0.001, time.perf_counter() - started)

            succeeded = [s for s in samples if s.succeeded]
            rate_limited = sum(1 for s in samples if s.status_code == 429)
            conc_rejected = sum(
                1
                for s in samples
                if s.status_code == 503
                and (s.error_code or "") in {"concurrency_limit_exceeded", "service_unavailable"}
            )
            timed_out = sum(
                1
                for s in samples
                if s.status_code == 504 or s.error_code in {"provider_timeout", "ReadTimeout"}
            )
            rejected = rate_limited + conc_rejected
            other_errors = max(
                0,
                len(samples) - len(succeeded) - rejected - timed_out,
            )

            status_counts: dict[str, int] = {}
            for s in samples:
                key = str(s.status_code)
                status_counts[key] = status_counts.get(key, 0) + 1

            limit_hit = rejected > 0 or (
                configured_max_in_flight is not None and level > configured_max_in_flight
            )
            if conc_rejected > 0:
                note = (
                    f"Concurrency limit enforced: {conc_rejected} request(s) cleanly rejected "
                    f"with HTTP 503 without deadlock."
                )
            elif rate_limited > 0:
                note = f"Rate limit triggered on {rate_limited} request(s) with HTTP 429."
            else:
                note = (
                    f"All {len(succeeded)}/{len(samples)} request(s) completed within acquire/request timeouts "
                    f"at observed concurrency {max_observed}."
                )

            level_results.append(
                ConcurrencyLevelResult(
                    requested_concurrency=level,
                    total_requests=len(samples),
                    successful_requests=len(succeeded),
                    rejected_requests=rejected,
                    rate_limited_429_count=rate_limited,
                    concurrency_rejected_503_count=conc_rejected,
                    timeout_count=timed_out,
                    other_error_count=other_errors,
                    max_observed_concurrency=max_observed,
                    duration_seconds=round(elapsed_s, 3),
                    requests_per_second=round(len(samples) / elapsed_s, 3),
                    end_to_end_latency=compute_latency_stats([s.end_to_end_ms for s in samples]),
                    status_code_counts=status_counts,
                    limit_reached=limit_hit,
                    behavior_note=note,
                )
            )

    async with httpx.AsyncClient(**client_kwargs) as client:
        if sample_resources:
            sampler = AsyncResourceSampler(
                phase="concurrency_load",
                interval_seconds=config.resource_sample_interval_seconds,
                enable_nvidia_smi=config.enable_nvidia_smi,
            )
            async with sampler.capture():
                await _run_all_levels(client)
            resource_summary = sampler.summary()
        else:
            await _run_all_levels(client)

    return ConcurrencyBenchmarkResult(
        mode=mode,
        target_url=config.target_base_url,
        requested_model=target_model,
        configured_max_in_flight=configured_max_in_flight,
        levels=level_results,
        resource_summary=resource_summary,
    )
