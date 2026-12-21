"""Repository for request_logs persistence operations."""

from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models.request_log import RequestLog


class RequestLogRepository:
    """Data-access layer for gateway request outcome logs."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def create(
        self,
        *,
        request_id: uuid.UUID,
        status: str,
        requested_model: str,
        selected_model: str | None = None,
        provider: str | None = None,
        latency_ms: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        request_metadata: dict[str, Any] | None = None,
        policy_name: str | None = None,
        policy_version: str | None = None,
    ) -> RequestLog:
        """Create and flush a request_logs record."""
        record = RequestLog(
            id=request_id,
            status=status,
            requested_model=requested_model,
            selected_model=selected_model,
            provider=provider,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            error_code=error_code,
            error_message=error_message[:500] if error_message else None,
            request_metadata=dict(request_metadata or {}),
            policy_name=policy_name,
            policy_version=policy_version,
        )
        self._db.add(record)
        self._db.flush()
        return record

    def get_by_id(self, request_id: uuid.UUID) -> RequestLog | None:
        """Fetch a request log by primary key UUID."""
        stmt = select(RequestLog).where(RequestLog.id == request_id)
        return self._db.scalar(stmt)

    def get_with_decision(self, request_id: uuid.UUID) -> RequestLog | None:
        """Fetch a request log eagerly joined with its routing decision."""
        stmt = (
            select(RequestLog)
            .options(joinedload(RequestLog.routing_decision))
            .where(RequestLog.id == request_id)
        )
        return self._db.scalar(stmt)

    def list_paginated(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
        model: str | None = None,
        policy: str | None = None,
    ) -> tuple[list[RequestLog], int]:
        """List request logs newest-first with optional filters and total count."""
        conditions = []
        if status:
            conditions.append(RequestLog.status == status)
        if model:
            conditions.append(RequestLog.selected_model == model)
        if policy:
            conditions.append(RequestLog.policy_name == policy)

        count_stmt = select(func.count(RequestLog.id))
        items_stmt = select(RequestLog)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            items_stmt = items_stmt.where(*conditions)

        total = int(self._db.scalar(count_stmt) or 0)
        items_stmt = (
            items_stmt.order_by(RequestLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self._db.scalars(items_stmt).all())
        return items, total
