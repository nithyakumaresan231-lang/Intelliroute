"""SQLAlchemy 2.x engine and database session lifecycle management."""

from collections.abc import Generator
import math
import time
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.exceptions import ServiceUnavailableError
from app.core.logging import get_logger

logger = get_logger(__name__)

_engine: Engine | None = None
_engine_key: str | None = None
_session_factory: sessionmaker[Session] | None = None


def _url_cache_key(url: URL) -> str:
    return url.render_as_string(hide_password=False)


def create_db_engine(settings: Settings) -> Engine:
    """Create a configured SQLAlchemy 2.x engine for PostgreSQL/psycopg."""
    url = settings.get_sqlalchemy_url()
    if url is None:
        raise RuntimeError("Database connection settings are not configured.")

    connect_args: dict[str, Any] = {}
    if url.drivername.startswith("postgresql"):
        connect_timeout = max(1, math.ceil(settings.healthcheck_timeout_seconds))
        connect_args["connect_timeout"] = connect_timeout

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        echo=settings.db_echo,
        connect_args=connect_args,
    )


def get_engine(settings: Settings | None = None) -> Engine:
    """Return a cached SQLAlchemy engine, creating it on first use."""
    global _engine, _engine_key, _session_factory
    cfg = settings or get_settings()
    url = cfg.get_sqlalchemy_url()
    if url is None:
        raise RuntimeError("Database connection settings are not configured.")

    cache_key = _url_cache_key(url)
    if _engine is None or _engine_key != cache_key:
        if _engine is not None:
            _engine.dispose()
        _engine = create_db_engine(cfg)
        _engine_key = cache_key
        _session_factory = sessionmaker(
            bind=_engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
    return _engine


def get_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    """Return the configured sessionmaker bound to the active engine."""
    get_engine(settings)
    if _session_factory is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Database session factory is not initialized.")
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    try:
        session_factory = get_session_factory()
    except RuntimeError as exc:
        raise ServiceUnavailableError("Database service is not configured.") from exc
    db = session_factory()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def dispose_engine() -> None:
    """Dispose the active SQLAlchemy engine and reset cached session factory."""
    global _engine, _engine_key, _session_factory
    if _engine is not None:
        _engine.dispose()
        logger.info("Database engine disposed")
    _engine = None
    _engine_key = None
    _session_factory = None


def check_database_health(settings: Settings | None = None) -> dict[str, Any]:
    """Probe PostgreSQL connectivity with SELECT 1 without exposing credentials."""
    cfg = settings or get_settings()
    if cfg.get_sqlalchemy_url() is None:
        return {
            "status": "unconfigured",
            "latency_ms": None,
            "detail": "DATABASE_URL is not set",
        }

    started = time.perf_counter()
    try:
        engine = get_engine(cfg)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return {
            "status": "healthy",
            "latency_ms": latency_ms,
        }
    except SQLAlchemyError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning("PostgreSQL readiness check failed", extra={"error_type": type(exc).__name__})
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "detail": f"Database check failed ({type(exc).__name__})",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning("PostgreSQL readiness check errored", extra={"error_type": type(exc).__name__})
        return {
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "detail": f"Database check failed ({type(exc).__name__})",
        }
