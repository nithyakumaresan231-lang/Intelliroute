"""Routing policy evaluation for adaptive, fixed_priority, and round_robin policies."""

from datetime import datetime, timezone
import sqlite3
from typing import Any
import uuid

import httpx
from pydantic import BaseModel
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.database.base import Base
from app.models import ModelConfig, ProviderHealth, RequestLog
from app.monitoring.resources import ResourceMonitor, ResourceObservation
from app.providers.base import LLMProvider
from app.providers.factory import ProviderFactory
from app.routing.engine import RoutingEngine
from app.routing.policies import RoundRobinPolicy
from app.schemas.provider import (
    ProviderGenerationRequest,
    ProviderGenerationResponse,
    ProviderHealthStatus,
    ProviderModelInfo,
)

SYNTHETIC_LABEL = "SYNTHETIC_MULTI_MODEL_SIMULATION"


class SyntheticRoutingPolicyOutcome(BaseModel):
    """Single routing policy result under a controlled synthetic scenario."""

    policy: str
    selected_model: str | None
    candidate_scores: dict[str, float] = {}
    excluded_models: dict[str, list[str]] = {}
    sequence: list[str] = []
    explanation: str


class SyntheticRoutingScenarioResult(BaseModel):
    """Comparative evaluation across all 3 policies for one synthetic scenario."""

    scenario_id: str
    title: str
    is_synthetic: bool = True
    simulation_label: str = SYNTHETIC_LABEL
    passed: bool
    assertion_summary: str
    policy_outcomes: list[SyntheticRoutingPolicyOutcome]


class LiveRoutingPolicyRun(BaseModel):
    """Single live gateway run for one policy (subject to registered model count)."""

    policy: str
    status_code: int
    succeeded: bool
    selected_model: str | None = None
    request_id: str | None = None
    latency_ms: float | None = None
    explanation: str | None = None


class RoutingEvaluationResult(BaseModel):
    """Combined synthetic multi-model policy evaluation and optional live check."""

    synthetic_total: int
    synthetic_passed: int
    synthetic_scenarios: list[SyntheticRoutingScenarioResult]
    live_runs: list[LiveRoutingPolicyRun] = []
    live_limitation_note: str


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


class _StubMonitor(ResourceMonitor):
    def __init__(self, obs: ResourceObservation) -> None:
        self._obs = obs

    def collect(self, *, enable_nvidia_smi: bool = True) -> ResourceObservation:
        return self._obs


class _FakeInventoryProvider(LLMProvider):
    def __init__(self, available_models: list[str]) -> None:
        self._available = list(available_models)

    @property
    def provider_name(self) -> str:
        return "ollama"

    async def list_models(self) -> list[ProviderModelInfo]:
        return [ProviderModelInfo(name=m) for m in self._available]

    async def health_check(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            healthy=True,
            provider="ollama",
            latency_ms=1.0,
            models_available=len(self._available),
        )

    async def generate(self, request: ProviderGenerationRequest) -> ProviderGenerationResponse:
        raise NotImplementedError("Routing benchmark does not invoke live generation")


def _obs(*, available_mb: int, cpu_percent: float = 20.0) -> ResourceObservation:
    return ResourceObservation(
        captured_at=datetime.now(timezone.utc),
        cpu_percent=cpu_percent,
        memory_used_mb=max(512, 16384 - available_mb),
        memory_available_mb=available_mb,
        memory_total_mb=16384,
        gpu_available=False,
        gpu_utilization_percent=None,
        gpu_memory_used_mb=None,
        gpu_memory_total_mb=None,
        source={
            "cpu": "synthetic_fixture",
            "memory": "synthetic_fixture",
            "gpu": "unavailable",
        },
    )


def _seed_synthetic_fleet(db: Session, *, include_heavy: bool = True) -> None:
    db.add(
        ModelConfig(
            name="synth-fast-1b",
            provider="ollama",
            provider_model_name="synth-fast-1b",
            enabled=True,
            priority=2,
            capability_tags=["general", "summarization"],
            context_window=8192,
            estimated_memory_mb=1024,
        )
    )
    db.add(
        ModelConfig(
            name="synth-balanced-3b",
            provider="ollama",
            provider_model_name="synth-balanced-3b",
            enabled=True,
            priority=1,
            capability_tags=["general", "coding", "reasoning"],
            context_window=32768,
            estimated_memory_mb=2560,
        )
    )
    if include_heavy:
        db.add(
            ModelConfig(
                name="synth-heavy-7b",
                provider="ollama",
                provider_model_name="synth-heavy-7b",
                enabled=True,
                priority=3,
                capability_tags=["general", "coding", "reasoning"],
                context_window=32768,
                estimated_memory_mb=6144,
            )
        )
    db.commit()


def _add_history_logs(
    db: Session,
    *,
    model_name: str,
    latencies_ms: list[float],
    failures: int = 0,
    health_state: str = "healthy",
) -> None:
    now = datetime.now(timezone.utc)
    for lat in latencies_ms:
        db.add(
            RequestLog(
                id=uuid.uuid4(),
                created_at=now,
                status="succeeded",
                requested_model="auto",
                selected_model=model_name,
                provider="ollama",
                latency_ms=lat,
                policy_name="adaptive",
                policy_version="v1",
            )
        )
    for _ in range(failures):
        db.add(
            RequestLog(
                id=uuid.uuid4(),
                created_at=now,
                status="failed",
                requested_model="auto",
                selected_model=model_name,
                provider="ollama",
                latency_ms=250.0,
                policy_name="adaptive",
                policy_version="v1",
            )
        )
    db.add(
        ProviderHealth(
            provider="ollama",
            model_name=model_name,
            state=health_state,
            consecutive_failures=failures,
        )
    )
    db.commit()


async def run_synthetic_routing_evaluation() -> list[SyntheticRoutingScenarioResult]:
    """Evaluate adaptive, fixed_priority, and round_robin using synthetic multi-model fixtures."""
    RoundRobinPolicy._cursor = 0
    settings = Settings(
        routing_min_history_samples=3,
        routing_latency_baseline_ms=1000,
        resource_memory_reserve_mb=256,
    )
    results: list[SyntheticRoutingScenarioResult] = []
    messages = [{"role": "user", "content": "Hello, share one short thought."}]

    # Scenario 1: Healthy fleet with differentiated history & resources
    with _make_memory_db()() as db:
        _seed_synthetic_fleet(db)
        _add_history_logs(db, model_name="synth-fast-1b", latencies_ms=[120.0, 140.0, 130.0])
        _add_history_logs(db, model_name="synth-balanced-3b", latencies_ms=[650.0, 700.0, 680.0])
        _add_history_logs(db, model_name="synth-heavy-7b", latencies_ms=[1800.0, 1900.0, 1850.0])

        engine = RoutingEngine(resource_monitor=_StubMonitor(_obs(available_mb=10240)))
        factory = ProviderFactory(settings)
        factory.register("ollama", lambda _s, _u: _FakeInventoryProvider(["synth-fast-1b", "synth-balanced-3b", "synth-heavy-7b"]))

        outcomes: list[SyntheticRoutingPolicyOutcome] = []
        adapt = await engine.route(db=db, settings=settings, factory=factory, messages=messages, metadata={"task_type": "general"}, policy_override="adaptive")
        outcomes.append(
            SyntheticRoutingPolicyOutcome(
                policy="adaptive",
                selected_model=adapt.selected_model.name,
                candidate_scores={s.candidate.model.name: round(s.total_score, 4) for s in adapt.selection.scores},
                explanation=adapt.explanation,
            )
        )
        fixed = await engine.route(db=db, settings=settings, factory=factory, messages=messages, metadata={"task_type": "general"}, policy_override="fixed_priority")
        outcomes.append(
            SyntheticRoutingPolicyOutcome(
                policy="fixed_priority",
                selected_model=fixed.selected_model.name,
                explanation=fixed.explanation,
            )
        )
        RoundRobinPolicy._cursor = 0
        rr_seq = []
        for _ in range(3):
            rr = await engine.route(db=db, settings=settings, factory=factory, messages=messages, metadata={"task_type": "general"}, policy_override="round_robin")
            rr_seq.append(rr.selected_model.name)
        outcomes.append(
            SyntheticRoutingPolicyOutcome(
                policy="round_robin",
                selected_model=rr_seq[0],
                sequence=rr_seq,
                explanation=f"Rotated cleanly across {rr_seq}.",
            )
        )
        passed = (
            adapt.selected_model.name == "synth-fast-1b"
            and fixed.selected_model.name == "synth-balanced-3b"
            and len(set(rr_seq)) == 3
        )
        results.append(
            SyntheticRoutingScenarioResult(
                scenario_id="healthy_multi_model_differentiation",
                title="Healthy Synthetic Fleet: Adaptive vs Fixed Priority vs Round Robin",
                passed=passed,
                assertion_summary="Adaptive picked lowest-latency fast model; fixed_priority picked priority=1; round_robin rotated all 3.",
                policy_outcomes=outcomes,
            )
        )

    # Scenario 2: Constrained memory excludes heavy model + degraded history shifts adaptive
    with _make_memory_db()() as db:
        _seed_synthetic_fleet(db)
        _add_history_logs(db, model_name="synth-fast-1b", latencies_ms=[2200.0], failures=3, health_state="degraded")
        _add_history_logs(db, model_name="synth-balanced-3b", latencies_ms=[320.0, 340.0, 310.0], health_state="healthy")
        _add_history_logs(db, model_name="synth-heavy-7b", latencies_ms=[900.0, 950.0, 920.0], health_state="healthy")

        engine = RoutingEngine(resource_monitor=_StubMonitor(_obs(available_mb=3200)))
        factory = ProviderFactory(settings)
        factory.register("ollama", lambda _s, _u: _FakeInventoryProvider(["synth-fast-1b", "synth-balanced-3b", "synth-heavy-7b"]))

        adapt = await engine.route(db=db, settings=settings, factory=factory, messages=messages, metadata={"task_type": "general"}, policy_override="adaptive")
        fixed = await engine.route(db=db, settings=settings, factory=factory, messages=messages, metadata={"task_type": "general"}, policy_override="fixed_priority")
        RoundRobinPolicy._cursor = 0
        rr_seq = [
            (await engine.route(db=db, settings=settings, factory=factory, messages=messages, metadata={"task_type": "general"}, policy_override="round_robin")).selected_model.name
            for _ in range(2)
        ]
        excl_map = {e.model_name: e.reasons for e in adapt.excluded_candidates}
        passed = (
            "synth-heavy-7b" in excl_map
            and adapt.selected_model.name == "synth-balanced-3b"
            and set(rr_seq) == {"synth-fast-1b", "synth-balanced-3b"}
        )
        results.append(
            SyntheticRoutingScenarioResult(
                scenario_id="constrained_memory_and_degraded_history",
                title="Low RAM (3200 MB) + Degraded Model Shift",
                passed=passed,
                assertion_summary="synth-heavy-7b excluded for insufficient RAM; adaptive avoided degraded synth-fast-1b and selected synth-balanced-3b.",
                policy_outcomes=[
                    SyntheticRoutingPolicyOutcome(
                        policy="adaptive",
                        selected_model=adapt.selected_model.name,
                        candidate_scores={s.candidate.model.name: round(s.total_score, 4) for s in adapt.selection.scores},
                        excluded_models=excl_map,
                        explanation=adapt.explanation,
                    ),
                    SyntheticRoutingPolicyOutcome(
                        policy="fixed_priority",
                        selected_model=fixed.selected_model.name,
                        excluded_models=excl_map,
                        explanation=fixed.explanation,
                    ),
                    SyntheticRoutingPolicyOutcome(
                        policy="round_robin",
                        selected_model=rr_seq[0],
                        excluded_models=excl_map,
                        sequence=rr_seq,
                        explanation=f"Rotated eligible candidates {rr_seq}.",
                    ),
                ],
            )
        )

    # Scenario 3: Determinism, tie-breaking, capability filtering & unavailable exclusion
    with _make_memory_db()() as db:
        db.add(
            ModelConfig(
                name="synth-alpha",
                provider="ollama",
                provider_model_name="synth-alpha",
                enabled=True,
                priority=1,
                capability_tags=["coding"],
                context_window=8192,
                estimated_memory_mb=1024,
            )
        )
        db.add(
            ModelConfig(
                name="synth-beta",
                provider="ollama",
                provider_model_name="synth-beta",
                enabled=True,
                priority=1,
                capability_tags=["coding"],
                context_window=8192,
                estimated_memory_mb=1024,
            )
        )
        db.add(
            ModelConfig(
                name="synth-gamma-disabled",
                provider="ollama",
                provider_model_name="synth-gamma-disabled",
                enabled=False,
                priority=0,
                capability_tags=["coding"],
                context_window=8192,
                estimated_memory_mb=512,
            )
        )
        db.commit()

        engine = RoutingEngine(resource_monitor=_StubMonitor(_obs(available_mb=8192)))
        factory = ProviderFactory(settings)
        factory.register("ollama", lambda _s, _u: _FakeInventoryProvider(["synth-alpha", "synth-beta"]))
        code_msgs = [{"role": "user", "content": "Refactor a Python function."}]
        r1 = await engine.route(db=db, settings=settings, factory=factory, messages=code_msgs, metadata={"task_type": "coding"}, policy_override="adaptive")
        r2 = await engine.route(db=db, settings=settings, factory=factory, messages=code_msgs, metadata={"task_type": "coding"}, policy_override="adaptive")
        excl_map = {e.model_name: e.reasons for e in r1.excluded_candidates}
        passed = (
            r1.selected_model.name == r2.selected_model.name == "synth-alpha"
            and "synth-gamma-disabled" in excl_map
        )
        results.append(
            SyntheticRoutingScenarioResult(
                scenario_id="determinism_tie_break_and_disabled_exclusion",
                title="Deterministic Tie-Breaking & Disabled Model Exclusion",
                passed=passed,
                assertion_summary="Equal-score tie broken deterministically toward 'synth-alpha' across repeats; disabled higher-priority model excluded.",
                policy_outcomes=[
                    SyntheticRoutingPolicyOutcome(
                        policy="adaptive",
                        selected_model=r1.selected_model.name,
                        candidate_scores={s.candidate.model.name: round(s.total_score, 4) for s in r1.selection.scores},
                        excluded_models=excl_map,
                        explanation=r1.explanation,
                    )
                ],
            )
        )

    return results


async def run_live_routing_evaluation(
    *,
    base_url: str,
    timeout_seconds: float = 60.0,
    max_tokens: int = 16,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LiveRoutingPolicyRun]:
    """Send 1 `auto` request per policy to the live gateway to document single-model parity."""
    runs: list[LiveRoutingPolicyRun] = []
    client_kwargs: dict[str, Any] = {
        "base_url": base_url.rstrip("/"),
        "timeout": httpx.Timeout(timeout=timeout_seconds, connect=5.0),
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    async with httpx.AsyncClient(**client_kwargs) as client:
        for policy in ("adaptive", "fixed_priority", "round_robin"):
            resp = await client.post(
                "/chat/completions",
                json={
                    "model": "auto",
                    "messages": [{"role": "user", "content": "Say ok."}],
                    "temperature": 0.0,
                    "max_tokens": max_tokens,
                    "metadata": {"source": "benchmark", "routing_policy": policy},
                },
            )
            body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            routing = body.get("routing") if isinstance(body.get("routing"), dict) else {}
            runs.append(
                LiveRoutingPolicyRun(
                    policy=policy,
                    status_code=resp.status_code,
                    succeeded=resp.status_code == 200 and body.get("status") == "succeeded",
                    selected_model=routing.get("selected_model") or body.get("model"),
                    request_id=body.get("id") or resp.headers.get("X-Request-ID"),
                    latency_ms=body.get("latency_ms"),
                    explanation=routing.get("explanation"),
                )
            )
    return runs


async def run_routing_evaluation(
    *,
    include_live: bool = False,
    base_url: str = "http://localhost:8000/api/v1",
    timeout_seconds: float = 60.0,
    max_tokens: int = 16,
    transport: httpx.AsyncBaseTransport | None = None,
) -> RoutingEvaluationResult:
    """Run synthetic multi-model policy comparisons and optional live policy parity check."""
    synthetic = await run_synthetic_routing_evaluation()
    live_runs: list[LiveRoutingPolicyRun] = []
    if include_live:
        live_runs = await run_live_routing_evaluation(
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            max_tokens=max_tokens,
            transport=transport,
        )
    return RoutingEvaluationResult(
        synthetic_total=len(synthetic),
        synthetic_passed=sum(1 for s in synthetic if s.passed),
        synthetic_scenarios=synthetic,
        live_runs=live_runs,
        live_limitation_note=(
            "Live Ollama deployment currently registers a single model (llama3.2:1b). "
            "All three policies therefore resolve to llama3.2:1b in live calls; multi-model "
            "selection differences above are verified strictly via synthetic fixtures."
        ),
    )
