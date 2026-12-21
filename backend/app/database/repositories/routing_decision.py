"""Repository for routing_decisions persistence operations."""

from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.routing_decision import RoutingDecision


class RoutingDecisionRepository:
    """Data-access layer for explainable routing decision records."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def create(
        self,
        *,
        request_id: uuid.UUID,
        policy_name: str,
        policy_version: str,
        selected_model_id: uuid.UUID | None,
        explanation: str,
        decision_trace: dict[str, Any],
    ) -> RoutingDecision:
        """Create and flush a routing_decisions record."""
        record = RoutingDecision(
            request_id=request_id,
            policy_name=policy_name,
            policy_version=policy_version,
            selected_model_id=selected_model_id,
            explanation=explanation,
            decision_trace=dict(decision_trace),
        )
        self._db.add(record)
        self._db.flush()
        return record

    def get_by_request_id(self, request_id: uuid.UUID) -> RoutingDecision | None:
        """Fetch the routing decision associated with a request ID."""
        stmt = select(RoutingDecision).where(RoutingDecision.request_id == request_id)
        return self._db.scalar(stmt)
