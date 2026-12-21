"""Comprehensive Phase 6 tests for retries, circuit breaker, fallback, rate limit, and concurrency."""

import asyncio
from collections.abc import Generator
import json
import os
import sqlite3
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
import redis.asyncio as redis_async
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    CircuitBreakerOpenError,
    ConcurrencyLimitExceededError,
    ProviderBadResponseError,
    RateLimitExceededError,
    ServiceUnavailableError,
)
from app.database.base import Base
from app.database.repositories import ProviderHealthRepository
from app.database.session import get_db
from app.main import create_app
from app.models import ModelConfig, RequestLog, RoutingDecision
from app.providers import OllamaProvider, ProviderFactory
from app.reliability import (
    CircuitBreakerManager,
    CircuitState,
    ConcurrencyLimiter,
    RedisRateLimiter,
    RetryExecutor,
)
from app.schemas.provider import ProviderErrorInfo, ProviderGenerationResponse
from app.services.gateway_service import GatewayService


def _create_test_session_factory() -> sessionmaker[Session]:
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


def _ok_gen(model: str = "m1", content: str = "ok") -> ProviderGenerationResponse:
    return ProviderGenerationResponse(
        request_id="req-1",
        provider="ollama",
        model=model,
        content=content,
        latency_ms=10,
        status="succeeded",
        finish_reason="stop",
    )


def _retryable_fail(model: str = "m1") -> ProviderGenerationResponse:
    return ProviderGenerationResponse(
        request_id="req-1",
        provider="ollama",
        model=model,
        latency_ms=5,
        status="timed_out",
        error=ProviderErrorInfo(
            code="provider_timeout",
            message="timed out",
            retryable=True,
            status_code=504,
        ),
    )


def _permanent_fail(model: str = "m1") -> ProviderGenerationResponse:
    return ProviderGenerationResponse(
        request_id="req-1",
        provider="ollama",
        model=model,
        latency_ms=5,
        status="failed",
        error=ProviderErrorInfo(
            code="provider_bad_response",
            message="malformed response",
            retryable=False,
            status_code=502,
        ),
    )


# ---------------------------------------------------------------------------
# 1. Retry tests
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_retry_succeeds_after_transient_failures_with_exponential_backoff() -> None:
    """RetryExecutor retries transient failures with exponential backoff and jitter, then succeeds."""
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    attempts = {"count": 0}

    async def flaky_call() -> ProviderGenerationResponse:
        attempts["count"] += 1
        if attempts["count"] < 3:
            return _retryable_fail()
        return _ok_gen()

    executor = RetryExecutor(
        max_attempts=3,
        initial_backoff_seconds=0.2,
        max_backoff_seconds=2.0,
        jitter_ratio=0.0,
        sleep_fn=fake_sleep,
    )
    outcome = await executor.execute(flaky_call, model="m1", provider="ollama")

    assert outcome.response.status == "succeeded"
    assert outcome.attempts == 3
    assert outcome.retry_delays_seconds == [0.2, 0.4]
    assert sleeps == [0.2, 0.4]


@pytest.mark.anyio
async def test_retry_exhaustion_and_no_retry_for_permanent_errors() -> None:
    """Exhausted transient failures return final failure; permanent failures never retry."""
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    executor = RetryExecutor(
        max_attempts=3,
        initial_backoff_seconds=0.1,
        max_backoff_seconds=1.0,
        jitter_ratio=0.2,
        sleep_fn=fake_sleep,
    )

    # Exhaustion
    calls_transient = {"n": 0}

    async def always_timeout() -> ProviderGenerationResponse:
        calls_transient["n"] += 1
        return _retryable_fail()

    res_exhausted = await executor.execute(always_timeout, model="m1", provider="ollama")
    assert calls_transient["n"] == 3
    assert res_exhausted.attempts == 3
    assert res_exhausted.response.status == "timed_out"
    assert len(sleeps) == 2

    # Permanent response failure -> 1 attempt, no sleep
    sleeps.clear()
    calls_perm = {"n": 0}

    async def permanent_resp() -> ProviderGenerationResponse:
        calls_perm["n"] += 1
        return _permanent_fail()

    res_perm = await executor.execute(permanent_resp, model="m1", provider="ollama")
    assert calls_perm["n"] == 1
    assert res_perm.attempts == 1
    assert sleeps == []

    # Permanent exception -> immediate raise on attempt 1
    calls_exc = {"n": 0}

    async def permanent_exc() -> ProviderGenerationResponse:
        calls_exc["n"] += 1
        raise ProviderBadResponseError("bad json")

    with pytest.raises(ProviderBadResponseError):
        await executor.execute(permanent_exc, model="m1", provider="ollama")
    assert calls_exc["n"] == 1


# ---------------------------------------------------------------------------
# 2. Circuit breaker tests
# ---------------------------------------------------------------------------


def test_circuit_breaker_closed_open_half_open_closed_and_provider_health_sync() -> None:
    """Circuit breaker transitions CLOSED -> OPEN -> HALF_OPEN -> CLOSED and syncs provider_health."""
    now = {"t": 100.0}
    cb = CircuitBreakerManager(
        failure_threshold=2,
        recovery_timeout_seconds=10.0,
        half_open_max_calls=1,
        clock_fn=lambda: now["t"],
    )
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        health_repo = ProviderHealthRepository(db)

        assert cb.acquire_or_raise(db, "ollama", "m1") == CircuitState.CLOSED
        cb.record_failure(db, "ollama", "m1", error_code="provider_timeout")
        row = health_repo.get_by_provider_and_model("ollama", "m1")
        assert row is not None and row.state == "degraded"
        assert cb.get_state(db, "ollama", "m1") == CircuitState.CLOSED

        # Second consecutive failure opens circuit
        cb.record_failure(db, "ollama", "m1", error_code="provider_timeout")
        assert cb.get_state(db, "ollama", "m1") == CircuitState.OPEN
        row = health_repo.get_by_provider_and_model("ollama", "m1")
        assert row is not None and row.state == "open"

        # Rejected while OPEN
        with pytest.raises(CircuitBreakerOpenError):
            cb.acquire_or_raise(db, "ollama", "m1")

        # Advance past recovery timeout -> HALF_OPEN trial allowed (max 1)
        now["t"] += 11.0
        assert cb.acquire_or_raise(db, "ollama", "m1") == CircuitState.HALF_OPEN
        with pytest.raises(CircuitBreakerOpenError):
            cb.acquire_or_raise(db, "ollama", "m1")

        # Failed HALF_OPEN trial re-opens circuit
        cb.record_failure(db, "ollama", "m1", error_code="provider_timeout")
        assert cb.get_state(db, "ollama", "m1") == CircuitState.OPEN
        assert health_repo.get_by_provider_and_model("ollama", "m1").state == "open"

        # Cooldown again -> HALF_OPEN -> success closes circuit
        now["t"] += 11.0
        assert cb.acquire_or_raise(db, "ollama", "m1") == CircuitState.HALF_OPEN
        cb.record_success(db, "ollama", "m1", latency_ms=42)
        assert cb.get_state(db, "ollama", "m1") == CircuitState.CLOSED
        row = health_repo.get_by_provider_and_model("ollama", "m1")
        assert row is not None and row.state == "healthy"
        assert row.consecutive_failures == 0


# ---------------------------------------------------------------------------
# 3. Fallback & Explicit semantics tests
# ---------------------------------------------------------------------------


def _build_multi_model_gateway_client(
    monkeypatch: pytest.MonkeyPatch,
    transport: httpx.AsyncBaseTransport,
    *,
    fallback_for_explicit: bool = False,
    retry_max_attempts: int = 2,
) -> tuple[TestClient, sessionmaker[Session]]:
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        db.add_all(
            [
                ModelConfig(
                    name="synthetic-primary",
                    provider="ollama",
                    provider_model_name="synthetic-primary",
                    enabled=True,
                    priority=10,
                ),
                ModelConfig(
                    name="synthetic-backup",
                    provider="ollama",
                    provider_model_name="synthetic-backup",
                    enabled=True,
                    priority=50,
                ),
            ]
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    settings = Settings(
        _env_file=None,
        database_url="",
        enable_nvidia_smi=False,
        rate_limit_enabled=False,
        retry_max_attempts=retry_max_attempts,
        retry_initial_backoff_seconds=0.0,
        circuit_breaker_failure_threshold=2,
        fallback_enabled_for_auto=True,
        fallback_enabled_for_explicit=fallback_for_explicit,
        fallback_max_attempts=3,
    )

    def _mock_factory(cfg: Settings) -> ProviderFactory:
        factory = ProviderFactory(cfg)
        factory.register("ollama", lambda _s, _u: OllamaProvider(transport=transport))
        return factory

    original_init = GatewayService.__init__

    def _patched_init(
        self: GatewayService,
        db: Session,
        cfg: Settings,
        *,
        provider_factory: ProviderFactory | None = None,
        provider_service=None,
        routing_engine=None,
        circuit_breaker=None,
        retry_executor=None,
    ) -> None:
        original_init(
            self,
            db,
            cfg,
            provider_factory=provider_factory or _mock_factory(cfg),
            provider_service=provider_service,
            routing_engine=routing_engine,
            circuit_breaker=circuit_breaker,
            retry_executor=retry_executor,
        )

    monkeypatch.setattr(GatewayService, "__init__", _patched_init)

    app = create_app(settings)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app), session_factory


def test_auto_routing_fallback_to_second_eligible_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When primary model fails in model='auto', fallback selects secondary model and persists trace."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "synthetic-primary"}, {"name": "synthetic-backup"}]},
            )
        payload = json.loads(request.content.decode("utf-8"))
        if payload["model"] == "synthetic-primary":
            return httpx.Response(503, json={"error": "primary overloaded"})
        return httpx.Response(
            200,
            json={
                "model": "synthetic-backup",
                "message": {"role": "assistant", "content": "backup-ok"},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 10,
                "eval_count": 2,
            },
        )

    client, session_factory = _build_multi_model_gateway_client(
        monkeypatch, httpx.MockTransport(handler)
    )
    req_id = str(uuid.uuid4())
    resp = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-ID": req_id},
        json={
            "model": "auto",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["model"] == "synthetic-backup"
    assert body["choices"][0]["message"]["content"] == "backup-ok"
    assert body["routing"]["fallback_used"] is True
    assert body["routing"]["original_model"] == "synthetic-primary"
    assert len(body["routing"]["fallback_attempts"]) == 1
    assert body["routing"]["fallback_attempts"][0]["model"] == "synthetic-primary"

    with session_factory() as db:
        row = db.get(RequestLog, uuid.UUID(req_id))
        assert row is not None
        assert row.status == "succeeded"
        assert row.selected_model == "synthetic-backup"
        assert row.routing_decision is not None
        assert row.routing_decision.decision_trace["original_model"] == "synthetic-primary"
        assert row.routing_decision.decision_trace["fallback_used"] is True
        assert row.routing_decision.decision_trace["final_outcome"] == "succeeded"


def test_fallback_exhaustion_returns_503_and_persists_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When all eligible models fail during fallback, standardized error and trace are persisted."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "synthetic-primary"}, {"name": "synthetic-backup"}]},
            )
        return httpx.Response(503, json={"error": "upstream down"})

    client, session_factory = _build_multi_model_gateway_client(
        monkeypatch, httpx.MockTransport(handler)
    )
    req_id = str(uuid.uuid4())
    resp = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-ID": req_id},
        json={"model": "auto", "messages": [{"role": "user", "content": "hello"}]},
    )

    assert resp.status_code == 503
    err = resp.json()["error"]
    assert err["code"] == "no_eligible_model"
    assert err["details"]["original_model"] == "synthetic-primary"
    assert len(err["details"]["fallback_attempts"]) == 2

    with session_factory() as db:
        row = db.get(RequestLog, uuid.UUID(req_id))
        assert row is not None
        assert row.status == "failed"
        assert row.error_code == "fallback_exhausted"
        assert row.routing_decision is not None
        assert row.routing_decision.decision_trace["final_outcome"] == "fallback_exhausted"


def test_explicit_model_preserves_no_silent_fallback_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit model request does not silently switch models unless fallback is explicitly enabled."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "synthetic-primary"}, {"name": "synthetic-backup"}]},
            )
        payload = json.loads(request.content.decode("utf-8"))
        if payload["model"] == "synthetic-primary":
            return httpx.Response(503, json={"error": "primary failed"})
        return httpx.Response(
            200,
            json={"model": "synthetic-backup", "message": {"role": "assistant", "content": "backup-ok"}},
        )

    client, _ = _build_multi_model_gateway_client(
        monkeypatch, httpx.MockTransport(handler), fallback_for_explicit=False
    )

    # Default: fails without falling back to synthetic-backup
    r_no_fb = client.post(
        "/api/v1/chat/completions",
        json={"model": "synthetic-primary", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r_no_fb.status_code == 502

    # Opt-in allow_fallback=True: falls back to synthetic-backup
    r_opt_in = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "synthetic-primary",
            "messages": [{"role": "user", "content": "hi"}],
            "metadata": {"allow_fallback": True},
        },
    )
    assert r_opt_in.status_code == 200
    assert r_opt_in.json()["model"] == "synthetic-backup"
    assert r_opt_in.json()["routing"]["fallback_used"] is True


# ---------------------------------------------------------------------------
# 4. Redis rate limiting tests
# ---------------------------------------------------------------------------


class _FakeAsyncRedis:
    def __init__(self, *, fail: bool = False) -> None:
        self._counts: dict[str, int] = {}
        self._fail = fail

    async def eval(self, _script: str, _numkeys: int, key: str, window: int) -> list[int]:
        if self._fail:
            raise RedisConnectionError("redis://secret:pw@redis:6379/0 refused")
        self._counts[key] = self._counts.get(key, 0) + 1
        return [self._counts[key], int(window)]

    async def aclose(self) -> None:
        return None


@pytest.mark.anyio
async def test_redis_rate_limiter_enforces_limits_and_failure_modes() -> None:
    """Rate limiter enforces HTTP 429 + Retry-After and supports fail_open vs fail_closed."""
    settings = Settings(
        _env_file=None,
        database_url="",
        rate_limit_enabled=True,
        rate_limit_requests=2,
        rate_limit_window_seconds=30,
        rate_limit_failure_mode="fail_open",
    )
    limiter = RedisRateLimiter(settings, redis_client=_FakeAsyncRedis())

    r1 = await limiter.check("client-a")
    assert r1.allowed is True
    assert r1.remaining == 1

    r2 = await limiter.check("client-a")
    assert r2.allowed is True
    assert r2.remaining == 0

    with pytest.raises(RateLimitExceededError) as exc_info:
        await limiter.check("client-a")
    assert exc_info.value.status_code == 429
    assert exc_info.value.headers is not None
    assert exc_info.value.headers["Retry-After"] == "30"

    # Redis unavailable with fail_open -> allowed cleanly
    limiter_open = RedisRateLimiter(settings, redis_client=_FakeAsyncRedis(fail=True))
    res_open = await limiter_open.check("client-a")
    assert res_open.allowed is True
    assert res_open.bypassed is True

    # Redis unavailable with fail_closed -> 503 without leaking Redis credentials
    settings_closed = settings.model_copy(update={"rate_limit_failure_mode": "fail_closed"})
    limiter_closed = RedisRateLimiter(settings_closed, redis_client=_FakeAsyncRedis(fail=True))
    with pytest.raises(ServiceUnavailableError) as closed_exc:
        await limiter_closed.check("client-a")
    assert "secret" not in closed_exc.value.message
    assert "redis://secret" not in closed_exc.value.message


# ---------------------------------------------------------------------------
# 5. Concurrency control tests
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_concurrency_limiter_bounds_in_flight_requests_without_deadlock() -> None:
    """ConcurrencyLimiter rejects excess simultaneous requests and releases cleanly."""
    limiter = ConcurrencyLimiter(max_in_flight=2, acquire_timeout_seconds=0.05)

    hold = asyncio.Event()

    async def worker() -> None:
        async with limiter.acquire(request_id="w"):
            await hold.wait()

    t1 = asyncio.create_task(worker())
    t2 = asyncio.create_task(worker())
    await asyncio.sleep(0.02)
    assert limiter.in_flight == 2

    with pytest.raises(ConcurrencyLimitExceededError) as exc_info:
        async with limiter.acquire(request_id="overflow"):
            pass
    assert exc_info.value.status_code == 503
    assert exc_info.value.headers is not None
    assert exc_info.value.headers["Retry-After"] == "1"

    hold.set()
    await asyncio.gather(t1, t2)
    assert limiter.in_flight == 0

    # Slot is cleanly reusable after release
    async with limiter.acquire(request_id="after"):
        assert limiter.in_flight == 1
    assert limiter.in_flight == 0


# ---------------------------------------------------------------------------
# 6. Live Redis + Ollama integration test
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.anyio
async def test_live_redis_rate_limiter_integration() -> None:
    """Integration test against live Docker Redis checking key lifecycle and 429 enforcement."""
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    client = redis_async.from_url(redis_url, socket_connect_timeout=1.5, socket_timeout=1.5, decode_responses=True)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip(f"Live Redis is not reachable at {redis_url}")

    try:
        settings = Settings(
            _env_file=None,
            database_url="",
            redis_url=redis_url,
            rate_limit_enabled=True,
            rate_limit_requests=2,
            rate_limit_window_seconds=5,
        )
        limiter = RedisRateLimiter(settings, redis_client=client)
        test_client_id = f"test-{uuid.uuid4()}"

        assert (await limiter.check(test_client_id)).remaining == 1
        assert (await limiter.check(test_client_id)).remaining == 0
        with pytest.raises(RateLimitExceededError):
            await limiter.check(test_client_id)
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 7. Focused Phase 6 audit verification tests
# ---------------------------------------------------------------------------


def test_retries_do_not_prematurely_open_circuit_breaker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One generation exhausting 3 retry attempts counts as 1 circuit-breaker failure, not 3."""
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "synthetic-primary"}]})
        attempts["count"] += 1
        return httpx.Response(503, json={"error": "transient 503"})

    session_factory = _create_test_session_factory()
    with session_factory() as db:
        db.add(
            ModelConfig(
                name="synthetic-primary",
                provider="ollama",
                provider_model_name="synthetic-primary",
                enabled=True,
            )
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    settings = Settings(
        _env_file=None,
        database_url="",
        rate_limit_enabled=False,
        retry_max_attempts=3,
        retry_initial_backoff_seconds=0.0,
        circuit_breaker_failure_threshold=2,
        fallback_enabled_for_explicit=False,
    )
    transport = httpx.MockTransport(handler)
    original_init = GatewayService.__init__

    def _patched_init(
        self: GatewayService,
        db: Session,
        cfg: Settings,
        *,
        provider_factory: ProviderFactory | None = None,
        provider_service=None,
        routing_engine=None,
        circuit_breaker=None,
        retry_executor=None,
    ) -> None:
        factory = ProviderFactory(cfg)
        factory.register("ollama", lambda _s, _u: OllamaProvider(transport=transport))
        original_init(
            self,
            db,
            cfg,
            provider_factory=factory,
            provider_service=provider_service,
            routing_engine=routing_engine,
            circuit_breaker=circuit_breaker,
            retry_executor=retry_executor,
        )

    monkeypatch.setattr(GatewayService, "__init__", _patched_init)

    app = create_app(settings)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)

    # First generation: 3 retry attempts fail, but circuit must remain CLOSED (1 < threshold 2)
    r1 = client.post(
        "/api/v1/chat/completions",
        json={"model": "synthetic-primary", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r1.status_code == 502
    assert attempts["count"] == 3
    assert app.state.circuit_breaker.get_state(None, "ollama", "synthetic-primary") == CircuitState.CLOSED

    # Second generation: another 3 retry attempts fail -> reaches threshold 2 -> OPEN
    r2 = client.post(
        "/api/v1/chat/completions",
        json={"model": "synthetic-primary", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r2.status_code == 502
    assert attempts["count"] == 6
    assert app.state.circuit_breaker.get_state(None, "ollama", "synthetic-primary") == CircuitState.OPEN

    # Third generation: immediately rejected by OPEN circuit without calling provider
    r3 = client.post(
        "/api/v1/chat/completions",
        json={"model": "synthetic-primary", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r3.status_code == 503
    assert r3.json()["error"]["code"] == "circuit_open"
    assert attempts["count"] == 6


@pytest.mark.anyio
async def test_half_open_permits_only_configured_trial_count_under_concurrency() -> None:
    """Under concurrent requests in HALF_OPEN, only half_open_max_calls=1 trial is allowed."""
    now = {"t": 100.0}
    cb = CircuitBreakerManager(
        failure_threshold=1,
        recovery_timeout_seconds=5.0,
        half_open_max_calls=1,
        clock_fn=lambda: now["t"],
    )
    cb.record_failure(None, "ollama", "m1", error_code="provider_timeout")
    assert cb.get_state(None, "ollama", "m1") == CircuitState.OPEN

    now["t"] += 6.0  # Cooldown expired -> next check enters HALF_OPEN

    async def try_acquire() -> str:
        try:
            state = cb.acquire_or_raise(None, "ollama", "m1")
            return f"allowed:{state.value}"
        except CircuitBreakerOpenError:
            return "rejected"

    outcomes = await asyncio.gather(*(try_acquire() for _ in range(5)))
    assert outcomes.count("allowed:half_open") == 1
    assert outcomes.count("rejected") == 4

    cb.record_success(None, "ollama", "m1", latency_ms=20)
    assert cb.get_state(None, "ollama", "m1") == CircuitState.CLOSED


@pytest.mark.anyio
async def test_concurrency_limiter_releases_slots_on_exception_cancellation_and_timeout() -> None:
    """Concurrency slots always release after provider exceptions, task cancellation, and timeout."""
    limiter = ConcurrencyLimiter(max_in_flight=1, acquire_timeout_seconds=0.05)

    # 1. Provider exception releases slot
    with pytest.raises(RuntimeError):
        async with limiter.acquire(request_id="exc"):
            raise RuntimeError("provider exploded")
    assert limiter.in_flight == 0

    # 2. Timeout inside guarded block releases slot
    with pytest.raises(TimeoutError):
        async with limiter.acquire(request_id="to"):
            await asyncio.wait_for(asyncio.sleep(1.0), timeout=0.01)
    assert limiter.in_flight == 0

    # 3. Cancelled task releases slot cleanly
    entered = asyncio.Event()

    async def cancellable() -> None:
        async with limiter.acquire(request_id="cancel"):
            entered.set()
            await asyncio.sleep(5.0)

    task = asyncio.create_task(cancellable())
    await entered.wait()
    assert limiter.in_flight == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert limiter.in_flight == 0

    # Slot remains usable afterwards
    async with limiter.acquire(request_id="final"):
        assert limiter.in_flight == 1
    assert limiter.in_flight == 0


def test_http_rate_limit_redis_unavailable_fail_open_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/v1/chat/completions honors fail_open (200) and fail_closed (503) when Redis fails."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        db.add(
            ModelConfig(
                name="llama3.2:1b",
                provider="ollama",
                provider_model_name="llama3.2:1b",
                enabled=True,
            )
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
        return httpx.Response(
            200,
            json={"model": "llama3.2:1b", "message": {"role": "assistant", "content": "ok"}},
        )

    transport = httpx.MockTransport(handler)
    original_init = GatewayService.__init__

    def _patched_init(
        self: GatewayService,
        db: Session,
        cfg: Settings,
        *,
        provider_factory: ProviderFactory | None = None,
        provider_service=None,
        routing_engine=None,
        circuit_breaker=None,
        retry_executor=None,
    ) -> None:
        factory = ProviderFactory(cfg)
        factory.register("ollama", lambda _s, _u: OllamaProvider(transport=transport))
        original_init(
            self,
            db,
            cfg,
            provider_factory=factory,
            provider_service=provider_service,
            routing_engine=routing_engine,
            circuit_breaker=circuit_breaker,
            retry_executor=retry_executor,
        )

    monkeypatch.setattr(GatewayService, "__init__", _patched_init)

    # fail_open -> succeeds
    s_open = Settings(
        _env_file=None,
        database_url="",
        rate_limit_enabled=True,
        rate_limit_failure_mode="fail_open",
    )
    app_open = create_app(s_open)
    app_open.state.rate_limiter = RedisRateLimiter(s_open, redis_client=_FakeAsyncRedis(fail=True))
    app_open.dependency_overrides[get_db] = _override_get_db
    app_open.dependency_overrides[get_settings] = lambda: s_open
    r_open = TestClient(app_open).post(
        "/api/v1/chat/completions",
        json={"model": "llama3.2:1b", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r_open.status_code == 200

    # fail_closed -> 503 without leaking Redis credentials
    s_closed = Settings(
        _env_file=None,
        database_url="",
        rate_limit_enabled=True,
        rate_limit_failure_mode="fail_closed",
    )
    app_closed = create_app(s_closed)
    app_closed.state.rate_limiter = RedisRateLimiter(
        s_closed, redis_client=_FakeAsyncRedis(fail=True)
    )
    app_closed.dependency_overrides[get_db] = _override_get_db
    app_closed.dependency_overrides[get_settings] = lambda: s_closed
    r_closed = TestClient(app_closed).post(
        "/api/v1/chat/completions",
        json={"model": "llama3.2:1b", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r_closed.status_code == 503
    assert r_closed.json()["error"]["code"] == "service_unavailable"
    assert "redis://secret" not in r_closed.text
