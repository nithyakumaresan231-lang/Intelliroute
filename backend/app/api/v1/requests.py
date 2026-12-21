"""Request history and routing explanation inspection endpoints."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.database.repositories import RequestLogRepository
from app.database.session import get_db
from app.schemas.common import ErrorResponseSchema
from app.schemas.requests import (
    RequestDetailResponse,
    RequestListResponse,
    RequestLogSummarySchema,
    RoutingDecisionDetailSchema,
)

router = APIRouter(prefix="/requests", tags=["requests"])


@router.get(
    "",
    response_model=RequestListResponse,
    summary="List gateway request history",
)
async def list_requests(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None),
    model: str | None = Query(default=None),
    policy: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> RequestListResponse:
    """Return paginated sanitized request logs ordered newest-first."""
    items, total = RequestLogRepository(db).list_paginated(
        limit=limit,
        offset=offset,
        status=status,
        model=model,
        policy=policy,
    )
    return RequestListResponse(
        items=[RequestLogSummarySchema.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{request_id}",
    response_model=RequestDetailResponse,
    summary="Get request detail and routing decision trace",
    responses={404: {"model": ErrorResponseSchema, "description": "Request log not found."}},
)
async def get_request_detail(
    request_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> RequestDetailResponse:
    """Return a single sanitized request record alongside its routing decision trace."""
    row = RequestLogRepository(db).get_with_decision(request_id)
    if row is None:
        raise NotFoundError(
            f"Request '{request_id}' was not found.",
            details={"request_id": str(request_id)},
        )
    decision = (
        RoutingDecisionDetailSchema.model_validate(row.routing_decision)
        if row.routing_decision is not None
        else None
    )
    return RequestDetailResponse(
        id=row.id,
        created_at=row.created_at,
        status=row.status,
        requested_model=row.requested_model,
        selected_model=row.selected_model,
        provider=row.provider,
        latency_ms=row.latency_ms,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        error_code=row.error_code,
        error_message=row.error_message,
        request_metadata=dict(row.request_metadata or {}),
        policy_name=row.policy_name,
        policy_version=row.policy_version,
        routing_decision=decision,
    )
