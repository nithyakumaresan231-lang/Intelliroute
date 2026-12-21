"""Pydantic response schemas for read-only Phase 8 benchmark report endpoints."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class BenchmarkSummaryMetricsSchema(BaseModel):
    """Headline metrics derived from a completed benchmark report."""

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


class BenchmarkRunSummarySchema(BaseModel):
    """Index record for one saved benchmark report file."""

    run_id: str
    generated_at: str
    suite_name: str
    mode: str
    status: Literal["completed", "partial", "failed"]
    target_url: str
    model: str
    summary: BenchmarkSummaryMetricsSchema


class BenchmarkRunListResponse(BaseModel):
    """List of completed benchmark reports discovered on disk."""

    execution_status: Literal["completed", "partial", "failed", "no_runs"]
    total: int
    items: list[BenchmarkRunSummarySchema] = Field(default_factory=list)


class BenchmarkLatestResponse(BaseModel):
    """Latest completed benchmark report or explicit no_runs status."""

    execution_status: Literal["completed", "partial", "failed", "no_runs"]
    report: dict[str, Any] | None = None
