"""Main routing engine orchestrating classification, telemetry, filtering, and selection."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import NoEligibleModelError
from app.database.repositories import ModelConfigRepository
from app.models.model_config import ModelConfig
from app.monitoring.resources import ResourceMonitor, ResourceObservation
from app.providers.base import LLMProvider
from app.providers.factory import ProviderFactory
from app.reliability.circuit_breaker import CircuitBreakerManager
from app.routing.classifier import TaskClassification, TaskClassifier
from app.routing.eligibility import EligibilityFilter, EligibleCandidate, ExcludedCandidate
from app.routing.history import HistoricalPerformanceService
from app.routing.policies import PolicySelectionResult, resolve_routing_policy


@dataclass(frozen=True)
class RoutingOutcome:
    """Complete explainable routing decision produced by RoutingEngine."""

    policy_name: str
    policy_version: str
    selected_model: ModelConfig
    provider: LLMProvider
    classification: TaskClassification
    resources: ResourceObservation
    candidates_considered: list[str]
    excluded_candidates: list[ExcludedCandidate]
    selection: PolicySelectionResult
    explanation: str
    decision_trace: dict[str, Any]


def _serialize_resources(resources: ResourceObservation) -> dict[str, Any]:
    return {
        "captured_at": resources.captured_at.isoformat(),
        "cpu_percent": resources.cpu_percent,
        "memory_used_mb": resources.memory_used_mb,
        "memory_available_mb": resources.memory_available_mb,
        "memory_total_mb": resources.memory_total_mb,
        "gpu_available": resources.gpu_available,
        "gpu_utilization_percent": resources.gpu_utilization_percent,
        "gpu_memory_used_mb": resources.gpu_memory_used_mb,
        "gpu_memory_total_mb": resources.gpu_memory_total_mb,
        "source": resources.source,
    }


class RoutingEngine:
    """Coordinates all modular Phase 5 routing stages for model='auto' requests."""

    def __init__(
        self,
        *,
        classifier: TaskClassifier | None = None,
        resource_monitor: ResourceMonitor | None = None,
        history_service: HistoricalPerformanceService | None = None,
        eligibility_filter: EligibilityFilter | None = None,
    ) -> None:
        self._classifier = classifier or TaskClassifier()
        self._resource_monitor = resource_monitor or ResourceMonitor()
        self._history_service = history_service or HistoricalPerformanceService()
        self._eligibility_filter = eligibility_filter or EligibilityFilter()

    async def route(
        self,
        *,
        db: Session,
        settings: Settings,
        factory: ProviderFactory,
        messages: Sequence[Any],
        metadata: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        policy_override: str | None = None,
        excluded_models: set[str] | None = None,
        circuit_breaker: CircuitBreakerManager | None = None,
    ) -> RoutingOutcome:
        """Execute full resource-aware routing pipeline and return an explainable decision."""
        policy_name = policy_override or settings.default_routing_policy
        policy = resolve_routing_policy(policy_name)

        classification = self._classifier.classify(messages, metadata=metadata)
        resources, _, _ = self._resource_monitor.collect_and_persist(db, settings)

        models = ModelConfigRepository(db).list_models(enabled_only=False)
        candidates_considered = [m.name for m in models]

        history_map = self._history_service.get_for_models(db, models, settings)

        eligible, excluded = await self._eligibility_filter.evaluate(
            models=models,
            task=classification,
            resources=resources,
            history_map=history_map,
            factory=factory,
            settings=settings,
            max_tokens=max_tokens,
            excluded_models=excluded_models,
            db=db,
            circuit_breaker=circuit_breaker,
        )

        try:
            selection = policy.select(
                eligible,
                excluded,
                resources=resources,
                settings=settings,
            )
        except NoEligibleModelError as exc:
            # Attach rich trace details so caller can persist the failed routing decision
            raise NoEligibleModelError(
                exc.message,
                details={
                    "policy_name": policy.policy_name,
                    "policy_version": policy.policy_version,
                    "task_classification": {
                        "category": classification.category,
                        "source": classification.source,
                        "matched_signals": classification.matched_signals,
                        "estimated_input_tokens": classification.estimated_input_tokens,
                    },
                    "resources": _serialize_resources(resources),
                    "candidates_considered": candidates_considered,
                    "excluded_candidates": [e.to_dict() for e in excluded],
                },
            ) from exc

        selected_candidate: EligibleCandidate = selection.selected
        decision_trace: dict[str, Any] = {
            "mode": "policy_routing",
            "policy_name": selection.policy_name,
            "policy_version": selection.policy_version,
            "routing_applied": True,
            "task_classification": {
                "category": classification.category,
                "source": classification.source,
                "matched_signals": classification.matched_signals,
                "estimated_input_tokens": classification.estimated_input_tokens,
            },
            "resources": _serialize_resources(resources),
            "candidates_considered": candidates_considered,
            "eligible_candidates": [c.model.name for c in eligible],
            "excluded_candidates": [e.to_dict() for e in excluded],
            "scores": [s.to_trace_dict() for s in selection.scores],
            "selected_model": selected_candidate.model.name,
            "selected_provider": selected_candidate.model.provider,
        }

        return RoutingOutcome(
            policy_name=selection.policy_name,
            policy_version=selection.policy_version,
            selected_model=selected_candidate.model,
            provider=selected_candidate.provider,
            classification=classification,
            resources=resources,
            candidates_considered=candidates_considered,
            excluded_candidates=excluded,
            selection=selection,
            explanation=selection.explanation,
            decision_trace=decision_trace,
        )
