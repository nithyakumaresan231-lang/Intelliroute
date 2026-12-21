"""Comprehensive Phase 5 tests for routing components, policies, telemetry, and model='auto'."""

from collections.abc import Generator
from datetime import datetime, timedelta, timezone
import os
import sqlite3
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.core.exceptions import NoEligibleModelError
from app.database.base import Base
from app.database.session import get_db
from app.main import create_app
from app.models import (
    ModelConfig,
    ProviderHealth,
    RequestLog,
    ResourceSnapshot,
    RoutingDecision,
)
from app.monitoring.resources import ResourceMonitor, ResourceObservation
from app.providers import OllamaProvider, ProviderFactory
from app.routing import (
    AdaptivePolicy,
    EligibilityFilter,
    FixedPriorityPolicy,
    HistoricalPerformanceService,
    RoundRobinPolicy,
    RoutingEngine,
    RoutingScorer,
    TaskClassifier,
)
from app.schemas.provider import ProviderMessage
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


def _cpu_only_observation(*, available_mb: int = 8192, cpu_percent: float = 20.0) -> ResourceObservation:
    return ResourceObservation(
        captured_at=datetime.now(timezone.utc),
        cpu_percent=cpu_percent,
        memory_used_mb=8192,
        memory_available_mb=available_mb,
        memory_total_mb=16384,
        gpu_available=False,
        gpu_utilization_percent=None,
        gpu_memory_used_mb=None,
        gpu_memory_total_mb=None,
        source={
            "cpu": "psutil",
            "memory": "psutil",
            "gpu": "nvidia_smi_not_found",
            "measured_fields": ["cpu_percent", "memory_used_mb", "memory_available_mb", "memory_total_mb"],
            "unavailable_fields": ["gpu_utilization_percent", "gpu_memory_used_mb", "gpu_memory_total_mb"],
        },
    )


def test_task_classifier_rules_hints_and_default_fallback() -> None:
    """TaskClassifier categorizes hints, coding, summarization, reasoning, and defaults safely."""
    classifier = TaskClassifier()

    c_hint = classifier.classify(
        [ProviderMessage(role="user", content="Hello there")],
        metadata={"task_type": "coding"},
    )
    assert c_hint.category == "coding"
    assert c_hint.source == "explicit_hint"

    c_code = classifier.classify(
        [ProviderMessage(role="user", content="Refactor this Python function:\n```python\ndef add(a, b): return a + b\n```")]
    )
    assert c_code.category == "coding"
    assert c_code.source == "rule_heuristic"

    c_sum = classifier.classify(
        [ProviderMessage(role="user", content="Summarize the key points and give a concise TL;DR.")]
    )
    assert c_sum.category == "summarization"

    c_reason = classifier.classify(
        [ProviderMessage(role="user", content="Analyze the trade-offs step by step and explain why.")]
    )
    assert c_reason.category == "reasoning"

    c_general = classifier.classify(
        [ProviderMessage(role="user", content="Good morning, how are you today?")]
    )
    assert c_general.category == "general"
    assert c_general.source == "default_fallback"


def test_resource_monitor_missing_gpu_and_interval_throttling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ResourceMonitor collects psutil telemetry, handles missing GPU honestly, and throttles DB writes."""
    monkeypatch.setattr("app.monitoring.resources.shutil.which", lambda _name: None)

    monitor = ResourceMonitor()
    obs = monitor.collect(enable_nvidia_smi=True)
    assert obs.cpu_percent is not None
    assert obs.memory_available_mb is not None and obs.memory_available_mb > 0
    assert obs.gpu_available is False
    assert obs.gpu_utilization_percent is None
    assert obs.gpu_memory_used_mb is None
    assert obs.gpu_memory_total_mb is None
    assert obs.source["gpu"] == "nvidia_smi_not_found"
    assert "gpu_utilization_percent" in obs.source["unavailable_fields"]

    session_factory = _create_test_session_factory()
    settings = Settings(_env_file=None, database_url="", resource_snapshot_interval_seconds=60)
    with session_factory() as db:
        _, snap1, persisted1 = monitor.collect_and_persist(db, settings)
        assert persisted1 is True
        assert snap1 is not None

        _, snap2, persisted2 = monitor.collect_and_persist(db, settings)
        assert persisted2 is False
        assert snap2 is not None and snap2.id == snap1.id

        assert db.query(ResourceSnapshot).count() == 1


@pytest.mark.anyio
async def test_eligibility_filtering_unknown_metadata_context_and_resources() -> None:
    """EligibilityFilter enforces constraints while keeping unknown metadata eligible."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        m_unknown = ModelConfig(
            name="unknown-meta-model",
            provider="ollama",
            provider_model_name="llama3.2:1b",
            enabled=True,
            priority=100,
            capability_tags=[],
            context_window=None,
            estimated_memory_mb=None,
        )
        m_disabled = ModelConfig(
            name="disabled-model",
            provider="ollama",
            provider_model_name="llama3.2:1b",
            enabled=False,
        )
        m_small_ctx = ModelConfig(
            name="tiny-ctx-model",
            provider="ollama",
            provider_model_name="llama3.2:1b",
            enabled=True,
            context_window=64,
        )
        m_heavy_ram = ModelConfig(
            name="huge-ram-model",
            provider="ollama",
            provider_model_name="llama3.2:1b",
            enabled=True,
            estimated_memory_mb=12000,
        )
        m_wrong_cap = ModelConfig(
            name="summary-only-model",
            provider="ollama",
            provider_model_name="llama3.2:1b",
            enabled=True,
            capability_tags=["summarization"],
        )
        m_missing_tag = ModelConfig(
            name="unpulled-model",
            provider="ollama",
            provider_model_name="llama3:70b",
            enabled=True,
        )
        models = [m_unknown, m_disabled, m_small_ctx, m_heavy_ram, m_wrong_cap, m_missing_tag]
        db.add_all(models)
        db.commit()

        settings = Settings(_env_file=None, database_url="", resource_memory_reserve_mb=256)
        factory = ProviderFactory(settings)
        factory.register(
            "ollama",
            lambda _s, _u: OllamaProvider(
                transport=httpx.MockTransport(
                    lambda _req: httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
                )
            ),
        )

        history_map = HistoricalPerformanceService().get_for_models(db, models, settings)
        task = TaskClassifier().classify(
            [ProviderMessage(role="user", content="Write a Python def sort_list(items) function")]
        )
        resources = _cpu_only_observation(available_mb=4096)

        eligible, excluded = await EligibilityFilter().evaluate(
            models=models,
            task=task,
            resources=resources,
            history_map=history_map,
            factory=factory,
            settings=settings,
            max_tokens=100,
        )

        assert [c.model.name for c in eligible] == ["unknown-meta-model"]
        excluded_map = {e.model_name: " ".join(e.reasons) for e in excluded}
        assert "disabled" in excluded_map["disabled-model"].lower()
        assert "context_window" in excluded_map["tiny-ctx-model"]
        assert "RAM" in excluded_map["huge-ram-model"]
        assert "capability_tags" in excluded_map["summary-only-model"]
        assert "not available" in excluded_map["unpulled-model"]


def test_historical_performance_and_deterministic_scoring() -> None:
    """Historical stats require min_samples and scoring ranks synthetic candidates deterministically."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        m_fast = ModelConfig(
            name="synthetic-fast",
            provider="ollama",
            provider_model_name="synthetic-fast",
            priority=100,
            estimated_memory_mb=1200,
        )
        m_slow = ModelConfig(
            name="synthetic-slow",
            provider="ollama",
            provider_model_name="synthetic-slow",
            priority=50,
            estimated_memory_mb=3200,
        )
        db.add_all([m_fast, m_slow])
        db.add(ProviderHealth(provider="ollama", model_name="synthetic-fast", state="healthy"))
        db.add(ProviderHealth(provider="ollama", model_name="synthetic-slow", state="degraded", consecutive_failures=2))

        now = datetime.now(timezone.utc)
        # 4 succeeded fast logs (>= min_samples=3)
        for i in range(4):
            db.add(
                RequestLog(
                    created_at=now - timedelta(minutes=i + 1),
                    status="succeeded",
                    requested_model="auto",
                    selected_model="synthetic-fast",
                    provider="ollama",
                    latency_ms=200 + i * 20,
                )
            )
        # Only 1 log for synthetic-slow (< min_samples=3 -> cold-start neutral)
        db.add(
            RequestLog(
                created_at=now - timedelta(minutes=2),
                status="failed",
                requested_model="auto",
                selected_model="synthetic-slow",
                provider="ollama",
                latency_ms=4000,
            )
        )
        db.commit()

        settings = Settings(_env_file=None, database_url="", routing_min_history_samples=3)
        hist = HistoricalPerformanceService().get_for_models(db, [m_fast, m_slow], settings)
        assert hist["synthetic-fast"].has_sufficient_history is True
        assert hist["synthetic-fast"].success_rate == 1.0
        assert hist["synthetic-fast"].avg_latency_ms == 230.0
        assert hist["synthetic-slow"].has_sufficient_history is False
        assert hist["synthetic-slow"].success_rate is None
        assert hist["synthetic-slow"].avg_latency_ms is None

        provider = OllamaProvider()
        from app.routing.eligibility import EligibleCandidate

        candidates = [
            EligibleCandidate(model=m_slow, provider=provider, history=hist["synthetic-slow"], notes=[]),
            EligibleCandidate(model=m_fast, provider=provider, history=hist["synthetic-fast"], notes=[]),
        ]
        resources = _cpu_only_observation(available_mb=6000)

        scores_run1 = RoutingScorer().score_candidates(candidates, resources=resources, settings=settings)
        scores_run2 = RoutingScorer().score_candidates(candidates, resources=resources, settings=settings)
        assert [s.candidate.model.name for s in scores_run1] == ["synthetic-fast", "synthetic-slow"]
        assert [s.total_score for s in scores_run1] == [s.total_score for s in scores_run2]
        for s in scores_run1:
            assert 0.0 <= s.resource_score <= 1.0
            assert 0.0 <= s.latency_score <= 1.0
            assert 0.0 <= s.reliability_score <= 1.0
            assert 0.0 <= s.priority_score <= 1.0
            assert 0.0 <= s.total_score <= 1.0


def test_single_candidate_multiple_policies_and_no_candidate_behavior() -> None:
    """Policies handle 0, 1, and N candidates honestly without fabricated comparisons."""
    settings = Settings(_env_file=None, database_url="")
    resources = _cpu_only_observation()
    provider = OllamaProvider()
    from app.routing.eligibility import EligibleCandidate, ExcludedCandidate
    from app.routing.history import HistoricalPerformance

    with pytest.raises(NoEligibleModelError):
        AdaptivePolicy().select(
            [],
            [ExcludedCandidate(model_name="m1", provider="ollama", reasons=["disabled"])],
            resources=resources,
            settings=settings,
        )

    m1 = ModelConfig(name="sole-model", provider="ollama", provider_model_name="sole-model", priority=100)
    m2 = ModelConfig(name="priority-model", provider="ollama", provider_model_name="priority-model", priority=10)
    h1 = HistoricalPerformance("sole-model", 60, 0, 0, False, None, None, "healthy", 0)
    h2 = HistoricalPerformance("priority-model", 60, 0, 0, False, None, None, "healthy", 0)

    c1 = EligibleCandidate(model=m1, provider=provider, history=h1, notes=[])
    c2 = EligibleCandidate(model=m2, provider=provider, history=h2, notes=[])

    sole_res = AdaptivePolicy().select([c1], [], resources=resources, settings=settings)
    assert sole_res.selected.model.name == "sole-model"
    assert "single eligible candidate" in sole_res.explanation.lower()

    prio_res = FixedPriorityPolicy().select([c1, c2], [], resources=resources, settings=settings)
    assert prio_res.selected.model.name == "priority-model"

    rr = RoundRobinPolicy()
    picks = [
        rr.select([c1, c2], [], resources=resources, settings=settings).selected.model.name
        for _ in range(4)
    ]
    assert picks == ["priority-model", "sole-model", "priority-model", "sole-model"]


@pytest.mark.anyio
async def test_auto_routing_end_to_end_persistence_and_inspection_endpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/v1/chat/completions with model='auto' selects best synthetic candidate and exposes traces."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        db.add_all(
            [
                ModelConfig(
                    name="synthetic-small",
                    provider="ollama",
                    provider_model_name="synthetic-small",
                    priority=20,
                    estimated_memory_mb=1200,
                    capability_tags=["general", "coding"],
                ),
                ModelConfig(
                    name="synthetic-large",
                    provider="ollama",
                    provider_model_name="synthetic-large",
                    priority=10,
                    estimated_memory_mb=16000,  # Excluded due to RAM limit
                    capability_tags=["general", "coding"],
                ),
            ]
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "synthetic-small"}, {"name": "synthetic-large"}]},
            )
        return httpx.Response(
            200,
            json={
                "model": "synthetic-small",
                "message": {"role": "assistant", "content": "def ok(): return True"},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 20,
                "eval_count": 7,
            },
        )

    transport = httpx.MockTransport(handler)
    settings = Settings(
        _env_file=None,
        database_url="",
        enable_nvidia_smi=False,
        rate_limit_enabled=False,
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
        routing_engine: RoutingEngine | None = None,
        **kwargs: object,
    ) -> None:
        original_init(
            self,
            db,
            cfg,
            provider_factory=provider_factory or _mock_factory(cfg),
            provider_service=provider_service,
            routing_engine=routing_engine,
            **kwargs,  # type: ignore[arg-type]
        )

    monkeypatch.setattr(GatewayService, "__init__", _patched_init)
    monkeypatch.setattr(
        ResourceMonitor,
        "collect",
        lambda self, enable_nvidia_smi=True: _cpu_only_observation(available_mb=6000),
    )

    app = create_app(settings)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)

    req_id = str(uuid.uuid4())
    resp = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-ID": req_id},
        json={
            "model": "auto",
            "messages": [{"role": "user", "content": "Write a Python def check() function"}],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == req_id
    assert body["model"] == "synthetic-small"
    assert body["routing"]["policy_name"] == "adaptive"
    assert body["routing"]["task_category"] == "coding"
    assert set(body["routing"]["candidates_considered"]) == {"synthetic-small", "synthetic-large"}
    assert body["routing"]["excluded_candidates"][0]["model"] == "synthetic-large"

    # Inspection APIs expose decision trace and resource snapshot without secrets
    detail_resp = client.get(f"/api/v1/requests/{req_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["routing_decision"]["policy_name"] == "adaptive"
    assert detail["routing_decision"]["decision_trace"]["selected_model"] == "synthetic-small"

    list_resp = client.get("/api/v1/requests?policy=adaptive")
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    res_resp = client.get("/api/v1/resources/current")
    assert res_resp.status_code == 200
    assert res_resp.json()["gpu_available"] is False
    assert res_resp.json()["memory_available_mb"] == 6000


def test_no_eligible_candidate_returns_503_and_persists_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When all models are excluded, model='auto' returns 503 no_eligible_model and persists explanation."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        db.add(
            ModelConfig(
                name="disabled-only",
                provider="ollama",
                provider_model_name="llama3.2:1b",
                enabled=False,
            )
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app = create_app(
        Settings(
            _env_file=None,
            database_url="",
            enable_nvidia_smi=False,
            rate_limit_enabled=False,
        )
    )
    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)

    req_id = str(uuid.uuid4())
    resp = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-ID": req_id},
        json={"model": "auto", "messages": [{"role": "user", "content": "hello"}]},
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "no_eligible_model"

    with session_factory() as db:
        row = db.get(RequestLog, uuid.UUID(req_id))
        assert row is not None
        assert row.status == "failed"
        assert row.error_code == "no_eligible_model"
        assert row.routing_decision is not None
        assert row.routing_decision.selected_model_id is None


@pytest.mark.integration
def test_live_auto_routing_with_docker_ollama() -> None:
    """Real integration test: model='auto' routes to live Docker Ollama llama3.2:1b."""
    ollama_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    try:
        probe = httpx.get(f"{ollama_url}/api/tags", timeout=2.0)
    except httpx.HTTPError:
        pytest.skip(f"Live Ollama service is not reachable at {ollama_url}")

    if probe.status_code != 200:
        pytest.skip(f"Live Ollama returned HTTP {probe.status_code}")

    session_factory = _create_test_session_factory()
    with session_factory() as db:
        db.add(
            ModelConfig(
                name="llama3.2:1b",
                provider="ollama",
                provider_model_name="llama3.2:1b",
                enabled=True,
                priority=100,
            )
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    settings = Settings(
        _env_file=None,
        database_url="",
        ollama_base_url=ollama_url,
        enable_nvidia_smi=False,
        rate_limit_enabled=False,
    )
    app = create_app(settings)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)

    req_id = str(uuid.uuid4())
    resp = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-ID": req_id},
        json={
            "model": "auto",
            "messages": [{"role": "user", "content": "Reply with one word: pong"}],
            "temperature": 0.0,
            "max_tokens": 16,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["model"] == "llama3.2:1b"
    assert body["routing"]["policy_name"] == "adaptive"
    assert "single eligible candidate" in body["routing"]["explanation"].lower()

    with session_factory() as db:
        row = db.get(RequestLog, uuid.UUID(req_id))
        assert row is not None
        assert row.status == "succeeded"
        assert row.routing_decision is not None
        assert row.routing_decision.decision_trace["routing_applied"] is True
