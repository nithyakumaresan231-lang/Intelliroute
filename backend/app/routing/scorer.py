"""Transparent, deterministic candidate scoring for adaptive routing."""

from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.monitoring.resources import ResourceObservation
from app.routing.eligibility import EligibleCandidate

NEUTRAL_COLD_START_SCORE = 0.5


@dataclass(frozen=True)
class CandidateScore:
    """Normalized score breakdown and total weighted score for an eligible candidate."""

    candidate: EligibleCandidate
    resource_score: float
    latency_score: float
    reliability_score: float
    priority_score: float
    total_score: float
    weights: dict[str, float]
    signal_sources: dict[str, str]

    def to_trace_dict(self) -> dict[str, Any]:
        return {
            "model": self.candidate.model.name,
            "provider": self.candidate.model.provider,
            "priority": self.candidate.model.priority,
            "total_score": self.total_score,
            "components": {
                "resource": self.resource_score,
                "latency": self.latency_score,
                "reliability": self.reliability_score,
                "priority": self.priority_score,
            },
            "weights": dict(self.weights),
            "signal_sources": dict(self.signal_sources),
            "history": {
                "sample_count": self.candidate.history.sample_count,
                "succeeded_count": self.candidate.history.succeeded_count,
                "has_sufficient_history": self.candidate.history.has_sufficient_history,
                "success_rate": self.candidate.history.success_rate,
                "avg_latency_ms": self.candidate.history.avg_latency_ms,
                "provider_health_state": self.candidate.history.provider_health_state,
            },
        }


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


class RoutingScorer:
    """Computes deterministic normalized scores for eligible candidates."""

    def score_candidates(
        self,
        candidates: list[EligibleCandidate],
        *,
        resources: ResourceObservation,
        settings: Settings,
    ) -> list[CandidateScore]:
        """Score and deterministically sort eligible candidates highest-first."""
        raw_weights = {
            "resource": settings.routing_weight_resource,
            "latency": settings.routing_weight_latency,
            "reliability": settings.routing_weight_reliability,
            "priority": settings.routing_weight_priority,
        }
        weight_sum = sum(raw_weights.values())
        if weight_sum <= 0:
            normalized_weights = {
                "resource": 0.25,
                "latency": 0.25,
                "reliability": 0.25,
                "priority": 0.25,
            }
        else:
            normalized_weights = {
                key: round(val / weight_sum, 4) for key, val in raw_weights.items()
            }

        scored: list[CandidateScore] = []
        for candidate in candidates:
            res_score, res_src = self._compute_resource_score(candidate, resources, settings)
            lat_score, lat_src = self._compute_latency_score(candidate, settings)
            rel_score, rel_src = self._compute_reliability_score(candidate)
            pri_score = self._compute_priority_score(candidate.model.priority)

            total = round(
                normalized_weights["resource"] * res_score
                + normalized_weights["latency"] * lat_score
                + normalized_weights["reliability"] * rel_score
                + normalized_weights["priority"] * pri_score,
                6,
            )
            scored.append(
                CandidateScore(
                    candidate=candidate,
                    resource_score=round(res_score, 4),
                    latency_score=round(lat_score, 4),
                    reliability_score=round(rel_score, 4),
                    priority_score=round(pri_score, 4),
                    total_score=total,
                    weights=normalized_weights,
                    signal_sources={
                        "resource": res_src,
                        "latency": lat_src,
                        "reliability": rel_src,
                        "priority": "configured_priority",
                    },
                )
            )

        # Deterministic sort: highest score, then lowest priority integer, then name alphabetically
        scored.sort(
            key=lambda item: (
                -item.total_score,
                item.candidate.model.priority,
                item.candidate.model.name,
            )
        )
        return scored

    def _compute_resource_score(
        self,
        candidate: EligibleCandidate,
        resources: ResourceObservation,
        settings: Settings,
    ) -> tuple[float, str]:
        cpu_headroom = (
            _clamp01(1.0 - (resources.cpu_percent / 100.0))
            if resources.cpu_percent is not None
            else NEUTRAL_COLD_START_SCORE
        )

        est_mb = candidate.model.estimated_memory_mb
        gpu_free = resources.gpu_memory_available_mb

        if est_mb is not None and resources.gpu_available and gpu_free is not None:
            mem_headroom = _clamp01((gpu_free - est_mb) / max(gpu_free, 1))
            return 0.4 * cpu_headroom + 0.6 * mem_headroom, "measured_cpu_and_gpu_vram"

        if est_mb is not None and resources.memory_available_mb is not None:
            usable = max(1, resources.memory_available_mb - settings.resource_memory_reserve_mb)
            mem_headroom = _clamp01((usable - est_mb) / usable)
            return 0.4 * cpu_headroom + 0.6 * mem_headroom, "measured_cpu_and_ram_vs_estimate"

        if resources.memory_available_mb is not None and resources.memory_total_mb:
            mem_ratio = _clamp01(resources.memory_available_mb / resources.memory_total_mb)
            return 0.5 * cpu_headroom + 0.5 * mem_ratio, "measured_cpu_and_system_ram"

        return cpu_headroom, "cpu_only_or_partial"

    def _compute_latency_score(
        self,
        candidate: EligibleCandidate,
        settings: Settings,
    ) -> tuple[float, str]:
        avg_ms = candidate.history.avg_latency_ms
        if avg_ms is None:
            return NEUTRAL_COLD_START_SCORE, "neutral_cold_start"
        baseline = max(1, settings.routing_latency_baseline_ms)
        return _clamp01(1.0 - (avg_ms / baseline)), "measured_request_logs"

    def _compute_reliability_score(
        self,
        candidate: EligibleCandidate,
    ) -> tuple[float, str]:
        state_scores = {
            "healthy": 1.0,
            "unknown": 0.7,
            "degraded": 0.4,
            "unavailable": 0.0,
            "open": 0.0,
        }
        health_base = state_scores.get(candidate.history.provider_health_state, 0.5)
        failure_penalty = min(0.3, 0.05 * max(0, candidate.history.consecutive_failures))
        health_score = _clamp01(health_base - failure_penalty)

        if candidate.history.success_rate is None:
            return (
                round(0.6 * health_score + 0.4 * NEUTRAL_COLD_START_SCORE, 4),
                "provider_health_with_neutral_cold_start",
            )
        return (
            round(0.4 * health_score + 0.6 * _clamp01(candidate.history.success_rate), 4),
            "measured_history_and_provider_health",
        )

    def _compute_priority_score(self, priority: int) -> float:
        bounded = max(0, priority)
        return round(1.0 / (1.0 + (bounded / 100.0)), 4)
