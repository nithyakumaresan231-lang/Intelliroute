"""Idempotent database seed CLI for verified local Ollama models."""

from sqlalchemy import inspect

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.database.session import dispose_engine, get_engine, get_session_factory
from app.services.model_registry import INITIAL_OLLAMA_MODEL, seed_initial_ollama_model_sync

logger = get_logger(__name__)


def run_seed() -> int:
    """Verify schema and idempotently seed the initial Ollama model."""
    settings = get_settings()
    configure_logging(settings)

    try:
        engine = get_engine(settings)
        if not inspect(engine).has_table("model_configs"):
            logger.error("model_configs table does not exist; run 'alembic upgrade head' first")
            return 1

        session_factory = get_session_factory(settings)
        with session_factory() as db:
            result = seed_initial_ollama_model_sync(
                db,
                settings,
                model_name=INITIAL_OLLAMA_MODEL,
            )

        logger.info(
            "Seed execution finished",
            extra={
                "model_name": result.model_name,
                "seeded": result.seeded,
                "newly_created": result.created,
                "available": result.available,
                "reason": result.reason,
            },
        )
        return 0 if result.seeded else 2
    finally:
        dispose_engine()


if __name__ == "__main__":
    raise SystemExit(run_seed())
