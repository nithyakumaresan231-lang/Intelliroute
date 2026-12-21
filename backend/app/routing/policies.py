"""Routing policies: adaptive, fixed_priority, and round_robin."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from threading import Lock

from app.core.config import Settings
from app.core.exceptions import BadRequestError, NoEligibleModelError
from app.monitoring.resources import ResourceObservation
from app.routing.eligibility import EligibleCandidate, ExcludedCandidate
from app.routing.scorer import CandidateScore, RoutingScorer


@dataclass(frozen=True)
class PolicySelectionResult:
    """Result returned by a RoutingPolicy selection step."""

    policy_name: str
    policy_version: str
    selected: EligibleCandidate
    scores: list[CandidateScore]
    explanation: str


class RoutingPolicy(ABC):
    """Base interface for candidate selection policies."""

    @property
    @abstractmethod
    def policy_name(self) -> str:
        """Canonical policy name."""

    @property
    @abstractmethod
    def policy_version(self) -> str:
        """Policy version string."""

    @abstractmethod
    def select(
        self,
        eligible: list[EligibleCandidate],
        excluded: list[ExcludedCandidate],
        *,
        resources: ResourceObservation,
        settings: Settings,
    ) -> PolicySelectionResult:
        """Select one candidate from the eligible list or raise NoEligibleModelError."""


class AdaptivePolicy(RoutingPolicy):
    """Resource-aware, history-informed deterministic weighted scoring policy."""

    def __init__(self, scorer: RoutingScorer | None = None) -> None:
        self._scorer = scorer or RoutingScorer()

    @property
    def policy_name(self) -> str:
        return "adaptive"

    @property
    def policy_version(self) -> str:
        return "v1"

    def select(
        self,
        eligible: list[EligibleCandidate],
        excluded: list[ExcludedCandidate],
        *,
        resources: ResourceObservation,
        settings: Settings,
    ) -> PolicySelectionResult:
        if not eligible:
            raise NoEligibleModelError(
                "No eligible model candidates are available for adaptive routing.",
                details={"excluded_candidates": [e.to_dict() for e in excluded]},
            )

        scored = self._scorer.score_candidates(
            eligible,
            resources=resources,
            settings=settings,
        )
        winner = scored[0]

        if len(scored) == 1:
            explanation = (
                f"Selected the sole eligible model '{winner.candidate.model.name}' "
                f"via adaptive policy (single eligible candidate; multi-model comparison not applicable, "
                f"score={winner.total_score:.4f})."
            )
        else:
            runner_up = scored[1]
            explanation = (
                f"Selected '{winner.candidate.model.name}' via adaptive policy "
                f"(score={winner.total_score:.4f} vs runner-up '{runner_up.candidate.model.name}' "
                f"score={runner_up.total_score:.4f}; components: "
                f"resource={winner.resource_score:.3f}, latency={winner.latency_score:.3f}, "
                f"reliability={winner.reliability_score:.3f}, priority={winner.priority_score:.3f})."
            )

        return PolicySelectionResult(
            policy_name=self.policy_name,
            policy_version=self.policy_version,
            selected=winner.candidate,
            scores=scored,
            explanation=explanation,
        )


class FixedPriorityPolicy(RoutingPolicy):
    """Baseline deterministic policy choosing the lowest configured priority integer."""

    @property
    def policy_name(self) -> str:
        return "fixed_priority"

    @property
    def policy_version(self) -> str:
        return "v1"

    def select(
        self,
        eligible: list[EligibleCandidate],
        excluded: list[ExcludedCandidate],
        *,
        resources: ResourceObservation,
        settings: Settings,
    ) -> PolicySelectionResult:
        if not eligible:
            raise NoEligibleModelError(
                "No eligible model candidates are available for fixed_priority routing.",
                details={"excluded_candidates": [e.to_dict() for e in excluded]},
            )

        ordered = sorted(
            eligible,
            key=lambda c: (c.model.priority, c.model.name),
        )
        winner = ordered[0]
        if len(ordered) == 1:
            explanation = (
                f"Selected the sole eligible model '{winner.model.name}' "
                f"via fixed_priority policy (priority={winner.model.priority})."
            )
        else:
            explanation = (
                f"Selected '{winner.model.name}' via fixed_priority policy "
                f"(lowest configured priority={winner.model.priority} among {len(ordered)} eligible candidates)."
            )
        return PolicySelectionResult(
            policy_name=self.policy_name,
            policy_version=self.policy_version,
            selected=winner,
            scores=[],
            explanation=explanation,
        )


class RoundRobinPolicy(RoutingPolicy):
    """Baseline deterministic round-robin policy over sorted eligible candidates."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._counter = 0

    @property
    def policy_name(self) -> str:
        return "round_robin"

    @property
    def policy_version(self) -> str:
        return "v1"

    def select(
        self,
        eligible: list[EligibleCandidate],
        excluded: list[ExcludedCandidate],
        *,
        resources: ResourceObservation,
        settings: Settings,
    ) -> PolicySelectionResult:
        if not eligible:
            raise NoEligibleModelError(
                "No eligible model candidates are available for round_robin routing.",
                details={"excluded_candidates": [e.to_dict() for e in excluded]},
            )

        ordered = sorted(
            eligible,
            key=lambda c: (c.model.priority, c.model.name),
        )
        with self._lock:
            index = self._counter % len(ordered)
            self._counter += 1

        winner = ordered[index]
        explanation = (
            f"Selected '{winner.model.name}' via round_robin policy "
            f"(slot {index + 1} of {len(ordered)} eligible candidates)."
        )
        return PolicySelectionResult(
            policy_name=self.policy_name,
            policy_version=self.policy_version,
            selected=winner,
            scores=[],
            explanation=explanation,
        )


_ROUND_ROBIN_SINGLETON = RoundRobinPolicy()


def resolve_routing_policy(policy_name: str) -> RoutingPolicy:
    """Resolve a RoutingPolicy instance by name."""
    normalized = policy_name.strip().lower()
    if normalized == "adaptive":
        return AdaptivePolicy()
    if normalized == "fixed_priority":
        return FixedPriorityPolicy()
    if normalized == "round_robin":
        return _ROUND_ROBIN_SINGLETON
    raise BadRequestError(
        f"Unsupported routing policy '{policy_name}'.",
        details={
            "routing_policy": policy_name,
            "supported_policies": ["adaptive", "fixed_priority", "round_robin"],
        },
    )
