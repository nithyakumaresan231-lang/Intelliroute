"""Model registry API endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import ServiceUnavailableError
from app.database.session import get_db
from app.schemas.model_registry import (
    ModelConfigSchema,
    ModelHealthSchema,
    ModelListResponse,
)
from app.services.model_registry import (
    ModelRegistryRecord,
    ModelRegistryService,
    probe_ollama_models_async,
)

router = APIRouter(prefix="/models", tags=["models"])


def _to_schema(record: ModelRegistryRecord) -> ModelConfigSchema:
    cfg = record.config
    health = (
        ModelHealthSchema.model_validate(record.health)
        if record.health is not None
        else ModelHealthSchema(state="unknown", consecutive_failures=0)
    )
    return ModelConfigSchema(
        id=cfg.id,
        name=cfg.name,
        provider=cfg.provider,
        provider_model_name=cfg.provider_model_name,
        base_url=cfg.base_url,
        enabled=cfg.enabled,
        priority=cfg.priority,
        capability_tags=list(cfg.capability_tags or []),
        context_window=cfg.context_window,
        estimated_memory_mb=cfg.estimated_memory_mb,
        metadata=dict(cfg.model_metadata or {}),
        health=health,
        created_at=cfg.created_at,
        updated_at=cfg.updated_at,
    )


@router.get("", response_model=ModelListResponse)
async def list_models(
    include_disabled: bool = Query(
        default=False,
        description="Include disabled models alongside enabled models.",
    ),
    verify_live: bool = Query(
        default=False,
        description="Probe Ollama /api/tags to refresh model availability status.",
    ),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ModelListResponse:
    """Return configured models from PostgreSQL with their latest health status."""
    try:
        service = ModelRegistryService(db)
        if verify_live:
            probe = await probe_ollama_models_async(settings)
            service.sync_ollama_availability(probe)
        records = service.list_models(include_disabled=include_disabled)
    except (SQLAlchemyError, RuntimeError) as exc:
        raise ServiceUnavailableError(
            "Model registry database is currently unavailable."
        ) from exc

    items = [_to_schema(record) for record in records]
    return ModelListResponse(models=items, total=len(items))
