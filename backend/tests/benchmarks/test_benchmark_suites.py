"""End-to-end tests for benchmark suites using isolated in-memory app and controlled mocks."""

import asyncio
from collections.abc import Generator
import sqlite3
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.database.base import Base
from app.database.session import get_db
from app.main import create_app
from app.models import ModelConfig
from app.providers.ollama import OllamaProvider
from app.reliability import RateLimitResult
from benchmarks.concurrency import run_concurrency_benchmark
from benchmarks.config import BenchmarkConfig
from benchmarks.latency import run_api_correctness_benchmark, run_latency_benchmark
from benchmarks.reliability import run_reliability_benchmark
from benchmarks.routing import run_routing_evaluation
from benchmarks.throughput import run_throughput_benchmark


def _create_isolated_app(
    *,
    max_in_flight: int = 4,
    acquire_timeout: float = 0.2,
    delay_seconds: float = 0.01,
):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection: sqlite3.Connection, _record: object) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    with session_factory() as db:
        db.add(
            ModelConfig(
                name="llama3.2:1b",
                provider="ollama",
                provider_model_name="llama3.2:1b",
                enabled=True,
                priority=1,
                capability_tags=["general", "coding"],
                context_window=8192,
                estimated_memory_mb=1024,
            )
        )
        db.commit()

    settings = Settings(
        rate_limit_enabled=False,
        concurrency_max_in_flight=max_in_flight,
        concurrency_acquire_timeout_seconds=acquire_timeout,
        resource_snapshot_interval_seconds=60,
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    class _AllowRateLimiter:
        async def check(self, _client_id: str) -> RateLimitResult:
            return RateLimitResult(allowed=True, limit=100, remaining=99, reset_seconds=60)

    app.state.rate_limiter = _AllowRateLimiter()

    async def _mock_ollama_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
        if request.url.path == "/api/chat":
            await asyncio.sleep(delay_seconds)
            return httpx.Response(
                200,
                json={
                    "model": "llama3.2:1b",
                    "message": {"role": "assistant", "content": "Adaptive routing ready."},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 10,
                    "eval_count": 5,
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    mock_transport = httpx.MockTransport(_mock_ollama_handler)
    return app, settings, mock_transport


@pytest.mark.anyio
async def test_correctness_latency_and_throughput_suites_against_isolated_app() -> None:
    app, settings, ollama_transport = _create_isolated_app(delay_seconds=0.015)

    def _build_mock_ollama(cfg: Settings, base_url: str | None) -> OllamaProvider:
        return OllamaProvider(
            base_url=base_url or cfg.ollama_base_url,
            connect_timeout=2.0,
            request_timeout=10.0,
            health_timeout=2.0,
            transport=ollama_transport,
        )

    cfg = BenchmarkConfig(
        target_base_url="http://testserver/api/v1",
        model="llama3.2:1b",
        latency_requests=3,
        throughput_requests=4,
        throughput_concurrency=2,
        resource_sample_interval_seconds=0.1,
    )
    asgi_transport = httpx.ASGITransport(app=app)

    with patch("app.providers.factory._build_ollama_provider", side_effect=_build_mock_ollama):
        correctness = await run_api_correctness_benchmark(
            cfg,
            transport=asgi_transport,
            mode="controlled_test",
        )
        assert correctness.total_checks == 5
        assert correctness.passed_checks == 5

        latency = await run_latency_benchmark(
            cfg,
            transport=asgi_transport,
            mode="controlled_test",
        )
        assert latency.successful_requests == 3
        assert latency.end_to_end.p50_ms is not None
        assert latency.provider_generation.p50_ms is not None
        assert latency.gateway_overhead.p50_ms is not None
        assert latency.end_to_end.avg_ms >= latency.provider_generation.avg_ms

        throughput = await run_throughput_benchmark(
            cfg,
            transport=asgi_transport,
            mode="controlled_test",
            sample_resources=True,
        )
        assert throughput.successful_requests == 4
        assert throughput.requests_per_second > 0
        assert throughput.resource_summary is not None
        assert throughput.resource_summary.sample_count >= 1


@pytest.mark.anyio
async def test_concurrency_suite_observes_rejection_when_limit_exceeded() -> None:
    # Slow generation (0.35s) + acquire timeout 0.01s + max_in_flight=2 ensures burst=4 rejects excess cleanly.
    app, settings, ollama_transport = _create_isolated_app(
        max_in_flight=2,
        acquire_timeout=0.01,
        delay_seconds=0.35,
    )

    def _build_mock_ollama(cfg: Settings, base_url: str | None) -> OllamaProvider:
        return OllamaProvider(
            base_url=base_url or cfg.ollama_base_url,
            connect_timeout=2.0,
            request_timeout=10.0,
            health_timeout=2.0,
            transport=ollama_transport,
        )

    cfg = BenchmarkConfig(
        target_base_url="http://testserver/api/v1",
        model="llama3.2:1b",
        concurrency_levels=[2, 4],
    )
    asgi_transport = httpx.ASGITransport(app=app)

    with patch("app.providers.factory._build_ollama_provider", side_effect=_build_mock_ollama):
        conc = await run_concurrency_benchmark(
            cfg,
            transport=asgi_transport,
            mode="controlled_test",
            configured_max_in_flight=2,
            sample_resources=False,
        )

    assert len(conc.levels) == 2
    assert conc.levels[0].successful_requests == 2
    assert conc.levels[1].successful_requests >= 2
    assert conc.levels[1].concurrency_rejected_503_count >= 1
    assert conc.levels[1].successful_requests + conc.levels[1].concurrency_rejected_503_count == 4
    assert conc.levels[1].limit_reached is True


@pytest.mark.anyio
async def test_reliability_benchmark_suite_passes_all_scenarios() -> None:
    res = await run_reliability_benchmark()
    assert res.total_scenarios == 6
    assert res.passed_scenarios == 6
    assert res.failed_scenarios == 0


@pytest.mark.anyio
async def test_routing_evaluation_synthetic_scenarios_pass_and_are_tagged() -> None:
    res = await run_routing_evaluation(include_live=False)
    assert res.synthetic_total == 3
    assert res.synthetic_passed == 3
    assert all(s.is_synthetic for s in res.synthetic_scenarios)
    assert all(s.simulation_label == "SYNTHETIC_MULTI_MODEL_SIMULATION" for s in res.synthetic_scenarios)
