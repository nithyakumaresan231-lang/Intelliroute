"""FastAPI application entry point for IntelliRoute."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import time
import uuid

import anyio
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect

from app.api.v1.benchmarks import router as benchmarks_router
from app.api.v1.chat import router as chat_router
from app.api.v1.health import router as health_router
from app.api.v1.models import router as models_router
from app.api.v1.requests import router as requests_router
from app.api.v1.resources import router as resources_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger, request_id_ctx
from app.database.session import dispose_engine, get_engine, get_session_factory
from app.reliability import CircuitBreakerManager, ConcurrencyLimiter, RedisRateLimiter
from app.services.model_registry import (
    INITIAL_OLLAMA_MODEL,
    ModelRegistryService,
    probe_ollama_models_async,
)

logger = get_logger(__name__)


async def _startup_seed_verified_models(settings: Settings) -> None:
    """Verify Ollama model presence and idempotently seed if schema is migrated."""
    if settings.get_sqlalchemy_url() is None:
        return
    try:
        def _has_table() -> bool:
            engine = get_engine(settings)
            return inspect(engine).has_table("model_configs")

        if not await anyio.to_thread.run_sync(_has_table):
            logger.info("Skipping startup model seed; model_configs table not migrated yet")
            return

        probe = await probe_ollama_models_async(settings)

        def _apply_seed():
            factory = get_session_factory(settings)
            with factory() as db:
                return ModelRegistryService(db).apply_ollama_seed_probe(
                    probe,
                    model_name=INITIAL_OLLAMA_MODEL,
                )

        result = await anyio.to_thread.run_sync(_apply_seed)
        logger.info(
            "Startup model registry verification complete",
            extra={
                "model_name": result.model_name,
                "seeded": result.seeded,
                "newly_created": result.created,
                "available": result.available,
                "reason": result.reason,
            },
        )
    except Exception as exc:
        logger.warning(
            "Startup model seed skipped due to initialization error",
            extra={"error_type": type(exc).__name__},
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup configuration and shutdown cleanup."""
    settings: Settings = app.state.settings
    configure_logging(settings)
    logger.info(
        "Starting IntelliRoute backend",
        extra={
            "app_env": settings.app_env,
            "api_v1_prefix": settings.api_v1_prefix,
        },
    )
    await _startup_seed_verified_models(settings)
    try:
        yield
    finally:
        dispose_engine()
        logger.info("IntelliRoute backend shutdown complete")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = settings or get_settings()
    configure_logging(cfg)

    application = FastAPI(
        title=cfg.app_name,
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    application.state.settings = cfg
    application.state.circuit_breaker = CircuitBreakerManager.from_settings(cfg)
    application.state.concurrency_limiter = ConcurrencyLimiter.from_settings(cfg)
    application.state.rate_limiter = RedisRateLimiter(cfg)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=cfg.cors_allow_credentials,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    @application.middleware("http")
    async def request_context_middleware(request: Request, call_next) -> Response:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        token = request_id_ctx.set(req_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.error(
                "Request failed with unhandled error",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": duration_ms,
                },
            )
            request_id_ctx.reset(token)
            raise
        else:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            response.headers["X-Request-ID"] = req_id
            logger.info(
                "HTTP request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
            request_id_ctx.reset(token)
            return response

    register_exception_handlers(application)

    # Root health routes (/health, /health/ready) and versioned routes (/api/v1/...)
    application.include_router(health_router)
    application.include_router(health_router, prefix=cfg.api_v1_prefix)
    application.include_router(models_router, prefix=cfg.api_v1_prefix)
    application.include_router(chat_router, prefix=cfg.api_v1_prefix)
    application.include_router(resources_router, prefix=cfg.api_v1_prefix)
    application.include_router(requests_router, prefix=cfg.api_v1_prefix)
    application.include_router(benchmarks_router, prefix=cfg.api_v1_prefix)

    return application


app = create_app()
