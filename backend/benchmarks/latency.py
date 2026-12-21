"""API correctness checks and separated gateway/provider latency benchmarking."""

from collections.abc import Sequence
from datetime import datetime, timezone
import math
import time
from typing import Any
import uuid

import httpx
from pydantic import BaseModel

from benchmarks.config import BenchmarkConfig


class LatencyStats(BaseModel):
    """Descriptive latency statistics in milliseconds."""

    count: int
    min_ms: float | None = None
    avg_ms: float | None = None
    p50_ms: float | None = None
    p95_ms: float | None = None
    p99_ms: float | None = None
    max_ms: float | None = None


class RequestTimingSample(BaseModel):
    """Per-request timing observation separating end-to-end vs generation time."""

    request_index: int
    requested_model: str
    selected_model: str | None = None
    policy_name: str | None = None
    status_code: int
    succeeded: bool
    request_id: str | None = None
    end_to_end_ms: float
    provider_generation_ms: float | None = None
    gateway_overhead_ms: float | None = None
    error_code: str | None = None


class LatencyBenchmarkResult(BaseModel):
    """Latency benchmark separating end-to-end gateway time from model generation."""

    mode: str
    target_url: str
    requested_model: str
    total_requests: int
    successful_requests: int
    failed_requests: int
    success_rate_percent: float
    end_to_end: LatencyStats
    provider_generation: LatencyStats
    gateway_overhead: LatencyStats
    samples: list[RequestTimingSample] = []
    notes: str


class CorrectnessCheckResult(BaseModel):
    """Single API correctness assertion result."""

    name: str
    passed: bool
    status_code: int | None = None
    request_id: str | None = None
    detail: str


class ApiCorrectnessResult(BaseModel):
    """Aggregated API correctness benchmark report."""

    mode: str
    total_checks: int
    passed_checks: int
    failed_checks: int
    checks: list[CorrectnessCheckResult]


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    if not sorted_vals:
        raise ValueError("Cannot compute percentile of empty sequence")
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return round(sorted_vals[lo], 2)
    frac = rank - lo
    val = sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])
    return round(val, 2)


def compute_latency_stats(samples: Sequence[float]) -> LatencyStats:
    """Compute min, average, P50, P95, P99, and max latency over measured samples."""
    if not samples:
        return LatencyStats(count=0)
    ordered = sorted(float(x) for x in samples)
    return LatencyStats(
        count=len(ordered),
        min_ms=round(ordered[0], 2),
        avg_ms=round(sum(ordered) / len(ordered), 2),
        p50_ms=_percentile(ordered, 50.0),
        p95_ms=_percentile(ordered, 95.0),
        p99_ms=_percentile(ordered, 99.0),
        max_ms=round(ordered[-1], 2),
    )


async def execute_timed_chat_request(
    client: httpx.AsyncClient,
    *,
    request_index: int,
    model: str,
    prompt_text: str,
    temperature: float,
    max_tokens: int,
    metadata: dict[str, Any] | None = None,
) -> RequestTimingSample:
    """Send one `/chat/completions` POST and separate wall-clock latency from provider time."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt_text}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "metadata": {"source": "benchmark", **(metadata or {})},
    }
    client_req_id = str(uuid.uuid4())
    started = time.perf_counter()
    try:
        resp = await client.post(
            "/chat/completions",
            json=payload,
            headers={"X-Request-ID": client_req_id},
        )
        e2e_ms = round((time.perf_counter() - started) * 1000.0, 2)
    except httpx.HTTPError as exc:
        e2e_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return RequestTimingSample(
            request_index=request_index,
            requested_model=model,
            status_code=0,
            succeeded=False,
            request_id=client_req_id,
            end_to_end_ms=e2e_ms,
            error_code=type(exc).__name__,
        )

    body: dict[str, Any] = {}
    try:
        parsed = resp.json()
        if isinstance(parsed, dict):
            body = parsed
    except ValueError:
        body = {}

    if resp.status_code == 200 and body.get("status") == "succeeded":
        gen_ms_raw = body.get("latency_ms")
        gen_ms = float(gen_ms_raw) if isinstance(gen_ms_raw, (int, float)) else None
        overhead_ms = round(max(0.0, e2e_ms - gen_ms), 2) if gen_ms is not None else None
        routing_info = body.get("routing") if isinstance(body.get("routing"), dict) else {}
        return RequestTimingSample(
            request_index=request_index,
            requested_model=model,
            selected_model=body.get("model"),
            policy_name=routing_info.get("policy_name"),
            status_code=200,
            succeeded=True,
            request_id=body.get("id") or resp.headers.get("X-Request-ID"),
            end_to_end_ms=e2e_ms,
            provider_generation_ms=round(gen_ms, 2) if gen_ms is not None else None,
            gateway_overhead_ms=overhead_ms,
        )

    err_obj = body.get("error") if isinstance(body.get("error"), dict) else {}
    return RequestTimingSample(
        request_index=request_index,
        requested_model=model,
        status_code=resp.status_code,
        succeeded=False,
        request_id=err_obj.get("request_id") or resp.headers.get("X-Request-ID"),
        end_to_end_ms=e2e_ms,
        error_code=err_obj.get("code") or f"http_{resp.status_code}",
    )


async def run_latency_benchmark(
    config: BenchmarkConfig,
    *,
    requested_model: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    mode: str = "live",
) -> LatencyBenchmarkResult:
    """Measure sequential end-to-end latency, model generation latency, and gateway overhead."""
    target_model = requested_model or config.model
    timeout = httpx.Timeout(timeout=config.request_timeout_seconds, connect=5.0)
    client_kwargs: dict[str, Any] = {
        "base_url": config.target_base_url.rstrip("/"),
        "timeout": timeout,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    samples: list[RequestTimingSample] = []
    async with httpx.AsyncClient(**client_kwargs) as client:
        for idx in range(config.latency_requests):
            sample = await execute_timed_chat_request(
                client,
                request_index=idx + 1,
                model=target_model,
                prompt_text=config.prompt_text,
                temperature=config.temperature,
                max_tokens=config.max_tokens,
                metadata={"benchmark_suite": "latency"},
            )
            samples.append(sample)

    succeeded = [s for s in samples if s.succeeded]
    e2e_vals = [s.end_to_end_ms for s in samples]
    gen_vals = [
        s.provider_generation_ms
        for s in succeeded
        if s.provider_generation_ms is not None
    ]
    overhead_vals = [
        s.gateway_overhead_ms
        for s in succeeded
        if s.gateway_overhead_ms is not None
    ]
    total = len(samples)
    rate = round((len(succeeded) / total) * 100.0, 2) if total else 0.0

    return LatencyBenchmarkResult(
        mode=mode,
        target_url=config.target_base_url,
        requested_model=target_model,
        total_requests=total,
        successful_requests=len(succeeded),
        failed_requests=total - len(succeeded),
        success_rate_percent=rate,
        end_to_end=compute_latency_stats(e2e_vals),
        provider_generation=compute_latency_stats(gen_vals),
        gateway_overhead=compute_latency_stats(overhead_vals),
        samples=samples,
        notes=(
            "End-to-end latency measures client wall-clock duration across HTTP + gateway + "
            "DB persistence + provider call; provider_generation reflects gateway-reported "
            "generation time; gateway_overhead = max(0, end_to_end - provider_generation)."
        ),
    )


async def run_api_correctness_benchmark(
    config: BenchmarkConfig,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    mode: str = "live",
    check_persistence: bool = True,
) -> ApiCorrectnessResult:
    """Run non-destructive API correctness checks against the target gateway."""
    timeout = httpx.Timeout(timeout=config.request_timeout_seconds, connect=5.0)
    client_kwargs: dict[str, Any] = {
        "base_url": config.target_base_url.rstrip("/"),
        "timeout": timeout,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    checks: list[CorrectnessCheckResult] = []
    captured_req_id: str | None = None

    async with httpx.AsyncClient(**client_kwargs) as client:
        # 1. Explicit model request + schema + X-Request-ID propagation
        explicit_req_id = str(uuid.uuid4())
        r_exp = await client.post(
            "/chat/completions",
            json={
                "model": config.model,
                "messages": [{"role": "user", "content": "Say ok."}],
                "temperature": 0.0,
                "max_tokens": 12,
                "metadata": {"source": "benchmark", "benchmark_suite": "correctness"},
            },
            headers={"X-Request-ID": explicit_req_id},
        )
        exp_ok = False
        exp_detail = f"HTTP {r_exp.status_code}"
        if r_exp.status_code == 200:
            body = r_exp.json()
            has_fields = all(
                k in body for k in ("id", "model", "provider", "status", "latency_ms", "choices", "routing")
            )
            id_match = (
                body.get("id") == explicit_req_id
                and r_exp.headers.get("X-Request-ID") == explicit_req_id
            )
            exp_ok = has_fields and id_match and body.get("model") == config.model
            captured_req_id = body.get("id")
            exp_detail = (
                f"model={body.get('model')}, latency_ms={body.get('latency_ms')}, id_propagated={id_match}"
            )
        checks.append(
            CorrectnessCheckResult(
                name="explicit_model_completion_and_request_id",
                passed=exp_ok,
                status_code=r_exp.status_code,
                request_id=explicit_req_id,
                detail=exp_detail,
            )
        )

        # 2. Automatic routing request (`model="auto"`)
        auto_req_id = str(uuid.uuid4())
        r_auto = await client.post(
            "/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "Write a tiny python return statement."}],
                "temperature": 0.0,
                "max_tokens": 12,
                "metadata": {
                    "source": "benchmark",
                    "benchmark_suite": "correctness",
                    "routing_policy": "adaptive",
                },
            },
            headers={"X-Request-ID": auto_req_id},
        )
        auto_ok = False
        auto_detail = f"HTTP {r_auto.status_code}"
        if r_auto.status_code == 200:
            body = r_auto.json()
            routing = body.get("routing") or {}
            auto_ok = (
                body.get("status") == "succeeded"
                and routing.get("policy_name") == "adaptive"
                and bool(routing.get("selected_model"))
                and bool(routing.get("explanation"))
            )
            auto_detail = (
                f"selected={routing.get('selected_model')}, policy={routing.get('policy_name')}"
            )
        checks.append(
            CorrectnessCheckResult(
                name="auto_model_routing",
                passed=auto_ok,
                status_code=r_auto.status_code,
                request_id=auto_req_id,
                detail=auto_detail,
            )
        )

        # 3. Invalid model request -> 404 model_not_found
        r_missing = await client.post(
            "/chat/completions",
            json={
                "model": "nonexistent-benchmark-model:999b",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
        missing_code = None
        if r_missing.headers.get("content-type", "").startswith("application/json"):
            missing_code = (r_missing.json().get("error") or {}).get("code")
        checks.append(
            CorrectnessCheckResult(
                name="invalid_model_returns_404",
                passed=r_missing.status_code == 404 and missing_code in {"not_found", "model_not_found"},
                status_code=r_missing.status_code,
                request_id=r_missing.headers.get("X-Request-ID"),
                detail=f"status={r_missing.status_code}, error_code={missing_code}",
            )
        )

        # 4. Invalid payload -> 422 validation_error
        r_bad = await client.post(
            "/chat/completions",
            json={"model": config.model, "messages": []},
        )
        bad_code = None
        if r_bad.headers.get("content-type", "").startswith("application/json"):
            bad_code = (r_bad.json().get("error") or {}).get("code")
        checks.append(
            CorrectnessCheckResult(
                name="invalid_payload_returns_422",
                passed=r_bad.status_code == 422 and bad_code == "validation_error",
                status_code=r_bad.status_code,
                request_id=r_bad.headers.get("X-Request-ID"),
                detail=f"status={r_bad.status_code}, error_code={bad_code}",
            )
        )

        # 5. Database persistence verification for the explicit request ID
        if check_persistence and captured_req_id:
            r_hist = await client.get(f"/requests/{captured_req_id}")
            persisted_ok = False
            persisted_detail = f"HTTP {r_hist.status_code}"
            if r_hist.status_code == 200:
                hist = r_hist.json()
                persisted_ok = (
                    hist.get("id") == captured_req_id
                    and hist.get("selected_model") == config.model
                    and hist.get("routing_decision") is not None
                )
                persisted_detail = (
                    f"persisted status={hist.get('status')}, selected_model={hist.get('selected_model')}"
                )
            checks.append(
                CorrectnessCheckResult(
                    name="database_persistence_verified",
                    passed=persisted_ok,
                    status_code=r_hist.status_code,
                    request_id=captured_req_id,
                    detail=persisted_detail,
                )
            )

    passed_count = sum(1 for c in checks if c.passed)
    return ApiCorrectnessResult(
        mode=mode,
        total_checks=len(checks),
        passed_checks=passed_count,
        failed_checks=len(checks) - passed_count,
        checks=checks,
    )
