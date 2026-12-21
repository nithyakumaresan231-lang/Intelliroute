"""Model eligibility filtering for adaptive and policy-based routing."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.model_config import ModelConfig
from app.monitoring.resources import ResourceObservation
from app.providers.base import LLMProvider
from app.providers.factory import ProviderFactory
from app.reliability.circuit_breaker import CircuitBreakerManager
from app.routing.classifier import TaskClassification
from app.routing.history import HistoricalPerformance


@dataclass(frozen=True)
class EligibleCandidate:
    """Candidate model that passed all hard eligibility constraints."""

    model: ModelConfig
    provider: LLMProvider
    history: HistoricalPerformance
    notes: list[str]


@dataclass(frozen=True)
class ExcludedCandidate:
    """Candidate model excluded from selection with explicit reasons."""

    model_name: str
    provider: str
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model_name,
            "provider": self.provider,
            "reasons": list(self.reasons),
        }


class EligibilityFilter:
    """Filters registered models against availability, capability, context, and resource rules."""

    async def evaluate(
        self,
        *,
        models: Sequence[ModelConfig],
        task: TaskClassification,
        resources: ResourceObservation,
        history_map: dict[str, HistoricalPerformance],
        factory: ProviderFactory,
        settings: Settings,
        max_tokens: int | None = None,
        excluded_models: set[str] | None = None,
        db: Session | None = None,
        circuit_breaker: CircuitBreakerManager | None = None,
    ) -> tuple[list[EligibleCandidate], list[ExcludedCandidate]]:
        """Evaluate every registered model and partition into eligible vs excluded."""
        eligible: list[EligibleCandidate] = []
        excluded: list[ExcludedCandidate] = []
        blocked_names = excluded_models or set()

        # Cache provider inventory lookups once per (provider, base_url) per request
        provider_cache: dict[tuple[str, str | None], LLMProvider] = {}
        inventory_cache: dict[tuple[str, str | None], set[str] | str] = {}

        required_tokens = task.estimated_input_tokens + (max_tokens or 0)

        for model in models:
            reasons: list[str] = []
            notes: list[str] = []
            history = history_map[model.name]

            if model.name in blocked_names:
                reasons.append("Excluded due to previous failure in current request fallback chain.")

            if not model.enabled:
                reasons.append("Model is disabled in the registry.")

            if circuit_breaker is not None:
                cb_allowed, cb_state, cb_reason = circuit_breaker.evaluate_eligibility(
                    db,
                    model.provider,
                    model.name,
                )
                if not cb_allowed and cb_reason:
                    reasons.append(cb_reason)
                elif cb_state.value == "half_open":
                    notes.append("Circuit breaker is HALF_OPEN; eligible for recovery trial.")
            elif history.provider_health_state == "open":
                reasons.append("Provider circuit state is 'open'.")

            # Resolve provider and check live availability
            cache_key = (model.provider.strip().lower(), model.base_url)
            provider_adapter: LLMProvider | None = None
            if not reasons:
                try:
                    if cache_key not in provider_cache:
                        provider_cache[cache_key] = factory.from_model_config(model)
                    provider_adapter = provider_cache[cache_key]
                except Exception as exc:
                    reasons.append(f"Provider '{model.provider}' could not be resolved ({type(exc).__name__}).")

            if provider_adapter is not None:
                if cache_key not in inventory_cache:
                    try:
                        live_models = await provider_adapter.list_models()
                        inventory_cache[cache_key] = {entry.name for entry in live_models}
                    except Exception as exc:
                        inventory_cache[cache_key] = f"Provider '{model.provider}' is unavailable ({type(exc).__name__})."

                inv = inventory_cache[cache_key]
                if isinstance(inv, str):
                    reasons.append(inv)
                elif model.provider_model_name not in inv:
                    reasons.append(
                        f"Model '{model.provider_model_name}' is not available on provider '{model.provider}'."
                    )

            # Capability compatibility (unknown/empty capability_tags must not disqualify)
            raw_tags = model.capability_tags or []
            if raw_tags:
                normalized_tags = {str(tag).strip().lower() for tag in raw_tags if str(tag).strip()}
                accepted = {task.category}
                if task.category == "general":
                    accepted.add("chat")
                if normalized_tags and normalized_tags.isdisjoint(accepted):
                    reasons.append(
                        f"Configured capability_tags {sorted(normalized_tags)} do not include task category '{task.category}'."
                    )
                else:
                    notes.append(f"Capability tags match task '{task.category}'.")
            else:
                notes.append("Capability tags not configured; model remains eligible.")

            # Context window check (when known)
            if model.context_window is not None:
                if required_tokens > model.context_window:
                    reasons.append(
                        f"Estimated token demand ({required_tokens}) exceeds configured context_window ({model.context_window})."
                    )
                else:
                    notes.append(
                        f"Estimated token demand ({required_tokens}) fits context_window ({model.context_window})."
                    )
            else:
                notes.append("Context window not configured; not disqualified.")

            # Resource constraint check (when estimated_memory_mb is configured)
            if model.estimated_memory_mb is not None:
                gpu_free = resources.gpu_memory_available_mb
                if resources.gpu_available and gpu_free is not None:
                    if model.estimated_memory_mb > gpu_free:
                        reasons.append(
                            f"Estimated memory ({model.estimated_memory_mb} MB) exceeds available GPU VRAM ({gpu_free} MB)."
                        )
                    else:
                        notes.append(
                            f"Estimated memory ({model.estimated_memory_mb} MB) fits available GPU VRAM ({gpu_free} MB)."
                        )
                elif resources.memory_available_mb is not None:
                    ram_headroom = max(
                        0,
                        resources.memory_available_mb - settings.resource_memory_reserve_mb,
                    )
                    if model.estimated_memory_mb > ram_headroom:
                        reasons.append(
                            f"Estimated memory ({model.estimated_memory_mb} MB) exceeds available RAM headroom ({ram_headroom} MB)."
                        )
                    else:
                        notes.append(
                            f"Estimated memory ({model.estimated_memory_mb} MB) fits available RAM headroom ({ram_headroom} MB)."
                        )
                else:
                    notes.append("Memory telemetry unavailable; estimated_memory_mb not enforced.")
            else:
                notes.append("Estimated memory requirement not configured; not disqualified.")

            if reasons:
                excluded.append(
                    ExcludedCandidate(
                        model_name=model.name,
                        provider=model.provider,
                        reasons=reasons,
                    )
                )
            elif provider_adapter is not None:
                eligible.append(
                    EligibleCandidate(
                        model=model,
                        provider=provider_adapter,
                        history=history,
                        notes=notes,
                    )
                )

        return eligible, excluded
