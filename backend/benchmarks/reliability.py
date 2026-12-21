"""Controlled failure-injection benchmark suite for Phase 6 reliability controls."""

import asyncio
import sqlite3
import time
from typing import Any

from pydantic import BaseModel
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.exceptions import (
    CircuitBreakerOpenError,
    ModelUnavailableError,
    NoEligibleModelError,
    ProviderTimeoutError,
    ServiceUnavailableError,
)
from app.database.base import Base
from app.database.repositories import ProviderHealthRepository
from app.models import ModelConfig
from app.providers.base import LLMProvider
from app.providers.factory import ProviderFactory
from app.reliability import CircuitBreakerManager, CircuitState, RedisRateLimiter
from app.schemas.chat import ChatCompletionRequest, ChatMessage
from app.schemas.provider import (
    ProviderErrorInfo,
    ProviderGenerationRequest,
    ProviderGenerationResponse,
    ProviderHealthStatus,
    ProviderModelInfo,
    ProviderTokenUsage,
)
from app.services.gateway_service import GatewayService


class ReliabilityScenarioResult(BaseModel):
    """Result of one controlled failure-injection scenario."""

    scenario: str
    passed: bool
    duration_ms: float
    detail: str
    observations: dict[str, Any] = {}


class ReliabilityBenchmarkResult(BaseModel):
    """Aggregated reliability evaluation across retries, circuit breaker, fallback, and Redis."""

    mode: str = "controlled_mock_failure_injection"
    total_scenarios: int
    passed_scenarios: int
    failed_scenarios: int
    scenarios: list[ReliabilityScenarioResult]


def _make_memory_db() -> sessionmaker[Session]:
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
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


class _ScriptedProvider(LLMProvider):
    """Deterministic fake provider scripted per-model for controlled reliability benchmarks."""

    def __init__(self, scripts: dict[str, list[ProviderGenerationResponse]]) -> None:
        self._scripts = {k: list(v) for k, v in scripts.items()}
        self.calls: dict[str, int] = {k: 0 for k in scripts}

    @property
    def provider_name(self) -> str:
        return "ollama"

    async def list_models(self) -> list[ProviderModelInfo]:
        return [ProviderModelInfo(name=name) for name in sorted(self._scripts)]

    async def health_check(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            healthy=True,
            provider="ollama",
            latency_ms=1.0,
            models_available=len(self._scripts),
        )

    async def generate(self, request: ProviderGenerationRequest) -> ProviderGenerationResponse:
        self.calls[request.model] = self.calls.get(request.model, 0) + 1
        queue = self._scripts.get(request.model) or []
        if len(queue) > 1:
            return queue.pop(0)
        if len(queue) == 1:
            return queue[0]
        return ProviderGenerationResponse(
            request_id=request.request_id,
            provider="ollama",
            model=request.model,
            latency_ms=5.0,
            status="succeeded",
            content="default ok",
            finish_reason="stop",
            usage=ProviderTokenUsage(prompt_tokens=4, completion_tokens=2, total_tokens=6),
        )


def _ok_resp(model: str, content: str = "ok") -> ProviderGenerationResponse:
    return ProviderGenerationResponse(
        request_id="bench-req",
        provider="ollama",
        model=model,
        content=content,
        latency_ms=8.0,
        status="succeeded",
        finish_reason="stop",
        usage=ProviderTokenUsage(prompt_tokens=5, completion_tokens=3, total_tokens=8),
    )


def _transient_fail(model: str) -> ProviderGenerationResponse:
    return ProviderGenerationResponse(
        request_id="bench-req",
        provider="ollama",
        model=model,
        latency_ms=4.0,
        status="timed_out",
        error=ProviderErrorInfo(
            code="provider_timeout",
            message="Simulated upstream timeout.",
            retryable=True,
            status_code=504,
        ),
    )


def _permanent_fail(model: str) -> ProviderGenerationResponse:
    return ProviderGenerationResponse(
        request_id="bench-req",
        provider="ollama",
        model=model,
        latency_ms=2.0,
        status="failed",
        error=ProviderErrorInfo(
            code="model_unavailable",
            message="Simulated missing model.",
            retryable=False,
            status_code=404,
        ),
    )


class _BrokenRedisClient:
    async def eval(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RedisConnectionError("Simulated Redis outage")

    async def aclose(self) -> None:
        return None


def _seed_models(db: Session, names_and_priorities: list[tuple[str, int]]) -> None:
    for name, prio in names_and_priorities:
        db.add(
            ModelConfig(
                name=name,
                provider="ollama",
                provider_model_name=name,
                enabled=True,
                priority=prio,
                capability_tags=["general"],
            )
        )
    db.commit()


async def run_reliability_benchmark() -> ReliabilityBenchmarkResult:
    """Evaluate retries, circuit breaker, recovery, fallback, timeout, and Redis failure modes."""
    scenarios: list[ReliabilityScenarioResult] = []
    base_settings = Settings(
        retry_max_attempts=3,
        retry_initial_backoff_seconds=0.01,
        retry_max_backoff_seconds=0.02,
        retry_jitter_ratio=0.0,
        circuit_breaker_failure_threshold=2,
        circuit_breaker_recovery_timeout_seconds=1.0,
        circuit_breaker_half_open_max_calls=1,
        fallback_enabled_for_auto=True,
        fallback_enabled_for_explicit=False,
    )

    # 1. Retry behavior: 2 transient timeouts followed by success
    t0 = time.perf_counter()
    factory_db = _make_memory_db()
    with factory_db() as db:
        _seed_models(db, [("bench-m1", 1)])
        prov = _ScriptedProvider(
            {"bench-m1": [_transient_fail("bench-m1"), _transient_fail("bench-m1"), _ok_resp("bench-m1")]}
        )
        factory = ProviderFactory(base_settings)
        factory.register("ollama", lambda _s, _u: prov)
        svc = GatewayService(db, base_settings, provider_factory=factory)
        resp = await svc.complete_chat(
            ChatCompletionRequest(
                model="bench-m1",
                messages=[ChatMessage(role="user", content="hello")],
            )
        )
        passed = resp.status == "succeeded" and prov.calls["bench-m1"] == 3
        scenarios.append(
            ReliabilityScenarioResult(
                scenario="retry_transient_failure_recovery",
                passed=passed,
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                detail=f"Recovered on attempt {prov.calls['bench-m1']}/3 with final status={resp.status}.",
                observations={"attempts": prov.calls["bench-m1"], "status": resp.status},
            )
        )

    # 2 & 3. Circuit breaker CLOSED -> OPEN -> HALF_OPEN -> CLOSED recovery
    t0 = time.perf_counter()
    now = [100.0]
    cb = CircuitBreakerManager(
        failure_threshold=2,
        recovery_timeout_seconds=5.0,
        half_open_max_calls=1,
        clock_fn=lambda: now[0],
    )
    with _make_memory_db()() as db:
        s1 = cb.record_failure(db, "ollama", "bench-m1", error_code="provider_timeout")
        s2 = cb.record_failure(db, "ollama", "bench-m1", error_code="provider_timeout")
        open_rejected = False
        try:
            cb.acquire_or_raise(db, "ollama", "bench-m1")
        except CircuitBreakerOpenError:
            open_rejected = True

        now[0] += 6.0  # Advance past recovery_timeout_seconds
        trial_permit = cb.acquire_or_raise(db, "ollama", "bench-m1")
        s3 = cb.record_success(db, "ollama", "bench-m1", latency_ms=9.0)
        health_row = ProviderHealthRepository(db).get_by_provider_and_model("ollama", "bench-m1")
        passed = (
            s1 == CircuitState.CLOSED
            and s2 == CircuitState.OPEN
            and open_rejected
            and trial_permit == CircuitState.HALF_OPEN
            and s3 == CircuitState.CLOSED
            and health_row is not None
            and health_row.state == "healthy"
        )
        scenarios.append(
            ReliabilityScenarioResult(
                scenario="circuit_breaker_open_half_open_recovery",
                passed=passed,
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                detail=(
                    f"Transitions: {s1.value} -> {s2.value} (rejected={open_rejected}) "
                    f"-> {trial_permit.value} -> {s3.value}; db_state={health_row.state if health_row else None}."
                ),
                observations={
                    "after_1_failure": s1.value,
                    "after_2_failures": s2.value,
                    "open_rejected": open_rejected,
                    "trial_state": trial_permit.value,
                    "recovered_state": s3.value,
                },
            )
        )

    # 4. Automatic fallback when primary model fails permanently
    t0 = time.perf_counter()
    with _make_memory_db()() as db:
        _seed_models(db, [("primary-m1", 1), ("secondary-m2", 2)])
        prov = _ScriptedProvider(
            {
                "primary-m1": [_permanent_fail("primary-m1")],
                "secondary-m2": [_ok_resp("secondary-m2", "fallback succeeded")],
            }
        )
        factory = ProviderFactory(base_settings)
        factory.register("ollama", lambda _s, _u: prov)
        svc = GatewayService(db, base_settings, provider_factory=factory)
        resp = await svc.complete_chat(
            ChatCompletionRequest(
                model="auto",
                messages=[ChatMessage(role="user", content="hello")],
                metadata={"routing_policy": "fixed_priority"},
            )
        )
        passed = (
            resp.status == "succeeded"
            and resp.model == "secondary-m2"
            and bool(resp.routing.fallback_used)
            and resp.routing.original_model == "primary-m1"
        )
        scenarios.append(
            ReliabilityScenarioResult(
                scenario="automatic_fallback_to_secondary_model",
                passed=passed,
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                detail=(
                    f"original={resp.routing.original_model}, selected={resp.model}, "
                    f"fallback_used={resp.routing.fallback_used}."
                ),
                observations={
                    "original_model": resp.routing.original_model,
                    "selected_model": resp.model,
                    "fallback_used": resp.routing.fallback_used,
                },
            )
        )

    # 5. Redis unavailability under fail_open and fail_closed
    t0 = time.perf_counter()
    open_rl = RedisRateLimiter(
        Settings(rate_limit_enabled=True, rate_limit_failure_mode="fail_open"),
        redis_client=_BrokenRedisClient(),
    )
    closed_rl = RedisRateLimiter(
        Settings(rate_limit_enabled=True, rate_limit_failure_mode="fail_closed"),
        redis_client=_BrokenRedisClient(),
    )
    open_res = await open_rl.check("bench-client")
    closed_rejected = False
    try:
        await closed_rl.check("bench-client")
    except ServiceUnavailableError:
        closed_rejected = True
    passed = open_res.allowed and open_res.bypassed and closed_rejected
    scenarios.append(
        ReliabilityScenarioResult(
            scenario="redis_unavailable_fail_open_and_fail_closed",
            passed=passed,
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            detail=f"fail_open allowed={open_res.allowed} bypassed={open_res.bypassed}; fail_closed raised 503={closed_rejected}.",
            observations={"fail_open_allowed": open_res.allowed, "fail_closed_503": closed_rejected},
        )
    )

    # 6. Provider timeout handling -> ProviderTimeoutError (504)
    t0 = time.perf_counter()
    with _make_memory_db()() as db:
        _seed_models(db, [("timeout-m1", 1)])
        prov = _ScriptedProvider({"timeout-m1": [_transient_fail("timeout-m1")]})
        factory = ProviderFactory(base_settings)
        factory.register("ollama", lambda _s, _u: prov)
        svc = GatewayService(db, base_settings, provider_factory=factory)
        timeout_raised = False
        try:
            await svc.complete_chat(
                ChatCompletionRequest(
                    model="timeout-m1",
                    messages=[ChatMessage(role="user", content="hello")],
                )
            )
        except ProviderTimeoutError:
            timeout_raised = True
        passed = timeout_raised and prov.calls["timeout-m1"] == 3
        scenarios.append(
            ReliabilityScenarioResult(
                scenario="provider_timeout_504_after_retry_exhaustion",
                passed=passed,
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                detail=f"ProviderTimeoutError raised={timeout_raised} after {prov.calls['timeout-m1']} retry attempts.",
                observations={"timeout_error_504": timeout_raised, "attempts": prov.calls["timeout-m1"]},
            )
        )

    # 7. Permanent error does NOT waste retries
    t0 = time.perf_counter()
    with _make_memory_db()() as db:
        _seed_models(db, [("perm-m1", 1)])
        prov = _ScriptedProvider({"perm-m1": [_permanent_fail("perm-m1")]})
        factory = ProviderFactory(base_settings)
        factory.register("ollama", lambda _s, _u: prov)
        svc = GatewayService(db, base_settings, provider_factory=factory)
        perm_raised = False
        try:
            await svc.complete_chat(
                ChatCompletionRequest(
                    model="perm-m1",
                    messages=[ChatMessage(role="user", content="hello")],
                )
            )
        except ModelUnavailableError:
            perm_raised = True
        passed = perm_raised and prov.calls["perm-m1"] == 1
        scenarios.append(
            ReliabilityScenarioResult(
                scenario="permanent_error_skips_retries",
                passed=passed,
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                detail=f"ModelUnavailableError raised={perm_raised} in {prov.calls['perm-m1']} attempt (0 retries).",
                observations={"error_raised": perm_raised, "attempts": prov.calls["perm-m1"]},
            )
        )

    passed_count = sum(1 for s in scenarios if s.passed)
    return ReliabilityBenchmarkResult(
        total_scenarios=len(scenarios),
        passed_scenarios=passed_count,
        failed_scenarios=len(scenarios) - passed_count,
        scenarios=scenarios,
    )
