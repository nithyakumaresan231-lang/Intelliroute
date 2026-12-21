"""Tests for SQLAlchemy ORM models, relationships, constraints, and Alembic migration."""

from io import StringIO
from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.base import Base
from app.models import (
    ModelConfig,
    ProviderHealth,
    RequestLog,
    ResourceSnapshot,
    RoutingDecision,
)


def _create_sqlite_session() -> Session:
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection: sqlite3.Connection, _record: object) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return Session(bind=engine)


def test_all_five_models_create_cleanly() -> None:
    """Verify all five Phase 2 ORM models persist and relate properly."""
    with _create_sqlite_session() as db:
        model = ModelConfig(
            name="llama3.2:1b",
            provider="ollama",
            provider_model_name="llama3.2:1b",
            capability_tags=[],
            model_metadata={"verified_in_ollama": True},
        )
        db.add(model)
        db.flush()

        req = RequestLog(
            status="succeeded",
            requested_model="auto",
            selected_model="llama3.2:1b",
            provider="ollama",
            latency_ms=120,
            input_tokens=10,
            output_tokens=20,
            request_metadata={"client": "test"},
            policy_name="fixed_priority",
            policy_version="v1",
        )
        db.add(req)
        db.flush()

        decision = RoutingDecision(
            request_id=req.id,
            policy_name="fixed_priority",
            policy_version="v1",
            selected_model_id=model.id,
            explanation="Selected lowest priority enabled model.",
            decision_trace={"candidates": ["llama3.2:1b"]},
        )
        snapshot = ResourceSnapshot(
            cpu_percent=18.5,
            memory_used_mb=4096,
            memory_available_mb=11400,
            gpu_available=False,
            source={"collector": "psutil"},
        )
        health = ProviderHealth(
            provider="ollama",
            model_name="llama3.2:1b",
            state="healthy",
            consecutive_failures=0,
            last_latency_ms=15,
        )
        db.add_all([decision, snapshot, health])
        db.commit()

        db.refresh(req)
        assert req.routing_decision is not None
        assert req.routing_decision.selected_model is not None
        assert req.routing_decision.selected_model.name == "llama3.2:1b"
        assert model.routing_decisions[0].id == decision.id


def test_constraints_and_foreign_key_behaviors() -> None:
    """Verify uniqueness constraints, 1:1 request->decision, and FK ondelete behavior."""
    with _create_sqlite_session() as db:
        m1 = ModelConfig(name="llama3.2:1b", provider="ollama", provider_model_name="llama3.2:1b")
        db.add(m1)
        db.commit()

        # Duplicate model name rejected
        db.add(ModelConfig(name="llama3.2:1b", provider="ollama", provider_model_name="llama3.2:1b"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # ProviderHealth unique on (provider, model_name) and partial unique for NULL model_name
        db.add(ProviderHealth(provider="ollama", model_name=None, state="healthy"))
        db.commit()
        db.add(ProviderHealth(provider="ollama", model_name=None, state="degraded"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # RoutingDecision FK SET NULL when ModelConfig is deleted; CASCADE when RequestLog is deleted
        req = RequestLog(status="succeeded", requested_model="auto")
        db.add(req)
        db.flush()
        decision = RoutingDecision(
            request_id=req.id,
            policy_name="fixed_priority",
            policy_version="v1",
            selected_model_id=m1.id,
            explanation="test",
            decision_trace={},
        )
        db.add(decision)
        db.commit()

        db.delete(m1)
        db.commit()
        db.refresh(decision)
        assert decision.selected_model_id is None

        db.delete(req)
        db.commit()
        assert db.get(RoutingDecision, decision.id) is None


def test_alembic_initial_migration_and_offline_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Alembic resolves single head and generates PostgreSQL DDL for all 5 tables."""
    backend_dir = Path(__file__).resolve().parents[1]
    ini_path = backend_dir / "alembic.ini"

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pass@postgres:5432/intelliroute")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        cfg = Config(str(ini_path))
        cfg.set_main_option("script_location", str(backend_dir / "alembic"))

        script = ScriptDirectory.from_config(cfg)
        assert script.get_heads() == ["0001_initial_schema"]

        sql_buffer = StringIO()
        cfg.output_buffer = sql_buffer
        command.upgrade(cfg, "head", sql=True)
        generated_sql = sql_buffer.getvalue()

        for table_name in (
            "model_configs",
            "provider_health",
            "request_logs",
            "resource_snapshots",
            "routing_decisions",
        ):
            assert f"CREATE TABLE {table_name}" in generated_sql
        assert "JSONB" in generated_sql
        assert "WHERE model_name IS NULL" in generated_sql
    finally:
        get_settings.cache_clear()
