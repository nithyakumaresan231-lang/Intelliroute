"""Tests for model registry service, idempotent seeding, and GET /api/v1/models."""

from collections.abc import Generator
import sqlite3

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.database.base import Base
from app.database.session import get_db
from app.main import create_app
from app.models import ModelConfig
from app.services.model_registry import (
    INITIAL_OLLAMA_MODEL,
    ModelRegistryService,
    OllamaProbeResult,
)


def _create_test_session_factory() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection: sqlite3.Connection, _record: object) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def _sample_probe_with_llama() -> OllamaProbeResult:
    return OllamaProbeResult(
        reachable=True,
        latency_ms=12,
        models={
            "llama3.2:1b": {
                "name": "llama3.2:1b",
                "size": 1321098329,
                "digest": "baf6a787fdff",
                "details": {
                    "family": "llama",
                    "parameter_size": "1.2B",
                    "quantization_level": "Q8_0",
                },
            }
        },
    )


def test_idempotent_seeding_preserves_custom_settings_and_no_fabricated_fields() -> None:
    """Seeding llama3.2:1b is idempotent and does not invent capabilities or RAM hints."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        service = ModelRegistryService(db)
        probe = _sample_probe_with_llama()

        first = service.apply_ollama_seed_probe(probe, model_name=INITIAL_OLLAMA_MODEL)
        assert first.seeded is True
        assert first.created is True
        assert first.available is True

        record = service.get_model("llama3.2:1b")
        assert record.config.provider == "ollama"
        assert record.config.capability_tags == []
        assert record.config.context_window is None
        assert record.config.estimated_memory_mb is None
        assert record.config.model_metadata["verified_in_ollama"] is True
        assert record.health is not None
        assert record.health.state == "healthy"

        # Simulate operator customization that must survive re-seeding
        record.config.priority = 10
        record.config.enabled = False
        db.commit()

        second = service.apply_ollama_seed_probe(probe, model_name=INITIAL_OLLAMA_MODEL)
        assert second.seeded is True
        assert second.created is False

        models = service.list_models(include_disabled=True)
        assert len(models) == 1
        assert models[0].config.priority == 10
        assert models[0].config.enabled is False


def test_missing_or_unreachable_ollama_does_not_seed_or_pull() -> None:
    """Missing model or unreachable Ollama never fabricates rows or pulls models."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        service = ModelRegistryService(db)

        missing_probe = OllamaProbeResult(reachable=True, models={}, latency_ms=8)
        missing_res = service.apply_ollama_seed_probe(missing_probe, model_name=INITIAL_OLLAMA_MODEL)
        assert missing_res.seeded is False
        assert missing_res.available is False
        assert missing_res.reason == "model_not_found_in_ollama"
        assert service.list_models(include_disabled=True) == []

        offline_probe = OllamaProbeResult(
            reachable=False,
            models={},
            latency_ms=2000,
            reason="ollama_unreachable",
        )
        offline_res = service.apply_ollama_seed_probe(offline_probe, model_name=INITIAL_OLLAMA_MODEL)
        assert offline_res.seeded is False
        assert offline_res.reason == "ollama_unreachable"
        assert service.list_models(include_disabled=True) == []

        with pytest.raises(NotFoundError):
            service.get_model("llama3.2:1b")


def test_existing_model_marked_unavailable_when_missing_in_ollama() -> None:
    """Previously seeded model transitions to unavailable when absent from Ollama."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        service = ModelRegistryService(db)
        service.apply_ollama_seed_probe(_sample_probe_with_llama())

        service.sync_ollama_availability(
            OllamaProbeResult(reachable=True, models={}, latency_ms=5)
        )
        record = service.get_model("llama3.2:1b")
        assert record.health is not None
        assert record.health.state == "unavailable"
        assert record.health.consecutive_failures == 1


def test_get_models_api_response_and_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    """GET /api/v1/models validates response schema, filters disabled, and refreshes live status."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        service = ModelRegistryService(db)
        service.apply_ollama_seed_probe(_sample_probe_with_llama())
        db.add(
            ModelConfig(
                name="disabled-model",
                provider="ollama",
                provider_model_name="disabled-model",
                enabled=False,
                priority=200,
            )
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    async def _mock_probe(_settings: Settings) -> OllamaProbeResult:
        return OllamaProbeResult(reachable=True, models={}, latency_ms=6)

    monkeypatch.setattr(
        "app.api.v1.models.probe_ollama_models_async",
        _mock_probe,
    )

    app = create_app(Settings(_env_file=None, database_url=""))
    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)

    resp = client.get("/api/v1/models")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["models"][0]["name"] == "llama3.2:1b"
    assert body["models"][0]["health"]["state"] == "healthy"
    assert body["models"][0]["context_window"] is None
    assert body["models"][0]["estimated_memory_mb"] is None

    resp_all = client.get("/api/v1/models?include_disabled=true")
    assert resp_all.status_code == 200
    assert resp_all.json()["total"] == 2
    assert resp_all.json()["models"][1]["health"]["state"] == "unknown"

    resp_live = client.get("/api/v1/models?verify_live=true")
    assert resp_live.status_code == 200
    assert resp_live.json()["models"][0]["health"]["state"] == "unavailable"


def test_get_models_returns_503_when_database_unavailable() -> None:
    """GET /api/v1/models returns standardized 503 error envelope on DB outage."""

    def _broken_db() -> Generator[Session, None, None]:
        raise OperationalError("SELECT 1", {}, Exception("db down"))
        yield  # pragma: no cover

    app = create_app(Settings(_env_file=None, database_url=""))
    app.dependency_overrides[get_db] = _broken_db
    client = TestClient(app)

    resp = client.get("/api/v1/models")
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "service_unavailable"


def test_seed_cli_logs_cleanly_without_logrecord_key_collisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify run_seed executes and logs without colliding with LogRecord fields."""
    from app.database import seed as seed_module

    session_factory = _create_test_session_factory()
    monkeypatch.setattr(seed_module, "get_engine", lambda _cfg: session_factory.kw["bind"])
    monkeypatch.setattr(seed_module, "get_session_factory", lambda _cfg: session_factory)
    monkeypatch.setattr(seed_module, "dispose_engine", lambda: None)
    monkeypatch.setattr(
        seed_module,
        "seed_initial_ollama_model_sync",
        lambda db, settings, model_name="llama3.2:1b": registry_result(db),
    )

    def registry_result(db: Session):
        return ModelRegistryService(db).apply_ollama_seed_probe(_sample_probe_with_llama())

    exit_code = seed_module.run_seed()
    assert exit_code == 0
