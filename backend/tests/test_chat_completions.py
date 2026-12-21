"""Tests for unified POST /api/v1/chat/completions gateway endpoint."""

from collections.abc import Generator
import json
import os
import sqlite3
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.database.base import Base
from app.database.session import get_db
from app.main import create_app
from app.models import ModelConfig, RequestLog, RoutingDecision
from app.providers import OllamaProvider, ProviderFactory
from app.services.gateway_service import GatewayService
from app.services.provider_service import ProviderService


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


def _seed_models(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        db.add(
            ModelConfig(
                name="llama3.2:1b",
                provider="ollama",
                provider_model_name="llama3.2:1b",
                enabled=True,
                priority=100,
            )
        )
        db.add(
            ModelConfig(
                name="disabled-llama",
                provider="ollama",
                provider_model_name="llama3.2:1b",
                enabled=False,
                priority=200,
            )
        )
        db.commit()


def _build_gateway_client(
    monkeypatch: pytest.MonkeyPatch,
    transport: httpx.AsyncBaseTransport,
) -> tuple[TestClient, sessionmaker[Session]]:
    session_factory = _create_test_session_factory()
    _seed_models(session_factory)
    settings = Settings(
        _env_file=None,
        database_url="",
        ollama_base_url="http://ollama:11434",
        rate_limit_enabled=False,
        retry_initial_backoff_seconds=0.0,
    )

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    def _mock_factory(cfg: Settings) -> ProviderFactory:
        factory = ProviderFactory(cfg)
        factory.register(
            "ollama",
            lambda _s, _url: OllamaProvider(
                base_url="http://ollama:11434",
                transport=transport,
            ),
        )
        return factory

    original_init = GatewayService.__init__

    def _patched_init(
        self: GatewayService,
        db: Session,
        cfg: Settings,
        *,
        provider_factory: ProviderFactory | None = None,
        provider_service: ProviderService | None = None,
        **kwargs: object,
    ) -> None:
        factory = provider_factory or _mock_factory(cfg)
        original_init(
            self,
            db,
            cfg,
            provider_factory=factory,
            provider_service=provider_service,
            **kwargs,  # type: ignore[arg-type]
        )

    monkeypatch.setattr(GatewayService, "__init__", _patched_init)

    app = create_app(settings)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app), session_factory


def test_successful_chat_completion_persistence_and_request_id(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Successful chat completion returns normalized OpenAI-aligned JSON and persists DB rows."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
        return httpx.Response(
            200,
            json={
                "model": "llama3.2:1b",
                "message": {"role": "assistant", "content": "pong"},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 18,
                "eval_count": 2,
            },
        )

    client, session_factory = _build_gateway_client(monkeypatch, httpx.MockTransport(handler))
    correlation_uuid = str(uuid.uuid4())
    secret_prompt = "SECRET_PROMPT_DO_NOT_PERSIST"

    resp = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-ID": correlation_uuid},
        json={
            "model": "llama3.2:1b",
            "messages": [{"role": "user", "content": secret_prompt}],
            "temperature": 0.1,
            "max_tokens": 32,
            "metadata": {"caller": "unit-test"},
        },
    )

    assert resp.status_code == 200
    assert resp.headers["X-Request-ID"] == correlation_uuid

    body = resp.json()
    assert body["id"] == correlation_uuid
    assert body["object"] == "chat.completion"
    assert body["model"] == "llama3.2:1b"
    assert body["provider"] == "ollama"
    assert body["status"] == "succeeded"
    assert isinstance(body["created"], int)
    assert body["latency_ms"] >= 0
    assert body["choices"] == [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "pong"},
            "finish_reason": "stop",
        }
    ]
    assert body["usage"] == {
        "prompt_tokens": 18,
        "completion_tokens": 2,
        "total_tokens": 20,
    }
    assert body["routing"]["policy_name"] == "explicit"
    assert body["routing"]["selected_model"] == "llama3.2:1b"

    # Verify PostgreSQL/ORM persistence and that raw prompt is NOT stored
    with session_factory() as db:
        req_uuid = uuid.UUID(correlation_uuid)
        log_row = db.get(RequestLog, req_uuid)
        assert log_row is not None
        assert log_row.status == "succeeded"
        assert log_row.requested_model == "llama3.2:1b"
        assert log_row.selected_model == "llama3.2:1b"
        assert log_row.provider == "ollama"
        assert log_row.input_tokens == 18
        assert log_row.output_tokens == 2
        assert log_row.latency_ms is not None and log_row.latency_ms >= 0
        assert log_row.request_metadata["user_metadata"] == {"caller": "unit-test"}
        assert secret_prompt not in json.dumps(log_row.request_metadata)

        assert log_row.routing_decision is not None
        assert log_row.routing_decision.request_id == req_uuid
        assert log_row.routing_decision.policy_name == "explicit"
        assert log_row.routing_decision.decision_trace["routing_applied"] is False

    # Verify structured logs include the same request_id
    captured = capsys.readouterr().out
    assert correlation_uuid in captured
    assert secret_prompt not in captured


def test_chat_completion_without_provider_token_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing token counts remain None in response and DB (never fabricated)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
        return httpx.Response(
            200,
            json={"model": "llama3.2:1b", "message": {"role": "assistant", "content": "ok"}},
        )

    client, session_factory = _build_gateway_client(monkeypatch, httpx.MockTransport(handler))
    resp = client.post(
        "/api/v1/chat/completions",
        json={"model": "llama3.2:1b", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["usage"] is None

    with session_factory() as db:
        log_row = db.get(RequestLog, uuid.UUID(body["id"]))
        assert log_row is not None
        assert log_row.input_tokens is None
        assert log_row.output_tokens is None


def test_missing_and_disabled_models_persist_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing (404) and disabled (400) models return standardized errors and log outcomes."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})

    client, session_factory = _build_gateway_client(monkeypatch, httpx.MockTransport(handler))

    # Missing model
    missing_resp = client.post(
        "/api/v1/chat/completions",
        json={"model": "nonexistent:1b", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert missing_resp.status_code == 404
    missing_err = missing_resp.json()["error"]
    assert missing_err["code"] == "not_found"

    # Disabled model
    disabled_resp = client.post(
        "/api/v1/chat/completions",
        json={"model": "disabled-llama", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert disabled_resp.status_code == 400
    disabled_err = disabled_resp.json()["error"]
    assert disabled_err["code"] == "model_disabled"

    with session_factory() as db:
        missing_row = db.get(RequestLog, uuid.UUID(missing_err["request_id"]))
        assert missing_row is not None
        assert missing_row.status == "failed"
        assert missing_row.error_code == "not_found"
        assert missing_row.routing_decision is None

        disabled_row = db.get(RequestLog, uuid.UUID(disabled_err["request_id"]))
        assert disabled_row is not None
        assert disabled_row.status == "failed"
        assert disabled_row.error_code == "model_disabled"
        assert disabled_row.routing_decision is not None


def test_provider_unavailable_timeout_and_failed_generation_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provider unreachable (503), timeout (504), and malformed payload (502) persist accurately."""

    def conn_error_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client_down, sf_down = _build_gateway_client(
        monkeypatch, httpx.MockTransport(conn_error_handler)
    )
    resp_down = client_down.post(
        "/api/v1/chat/completions",
        json={"model": "llama3.2:1b", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp_down.status_code == 503
    assert resp_down.json()["error"]["code"] == "provider_unavailable"
    with sf_down() as db:
        row = db.get(RequestLog, uuid.UUID(resp_down.json()["error"]["request_id"]))
        assert row is not None
        assert row.status == "failed"
        assert row.error_code == "provider_unavailable"
        assert row.routing_decision is not None

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
        raise httpx.ReadTimeout("timeout", request=request)

    client_to, sf_to = _build_gateway_client(monkeypatch, httpx.MockTransport(timeout_handler))
    resp_to = client_to.post(
        "/api/v1/chat/completions",
        json={"model": "llama3.2:1b", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp_to.status_code == 504
    assert resp_to.json()["error"]["code"] == "provider_timeout"
    with sf_to() as db:
        row = db.get(RequestLog, uuid.UUID(resp_to.json()["error"]["request_id"]))
        assert row is not None
        assert row.status == "timed_out"
        assert row.error_code == "provider_timeout"
        assert row.routing_decision is not None

    def bad_payload_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
        return httpx.Response(500, json={"error": "ollama internal error"})

    client_bad, sf_bad = _build_gateway_client(
        monkeypatch, httpx.MockTransport(bad_payload_handler)
    )
    resp_bad = client_bad.post(
        "/api/v1/chat/completions",
        json={"model": "llama3.2:1b", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp_bad.status_code == 502
    assert resp_bad.json()["error"]["code"] == "provider_http_error"
    with sf_bad() as db:
        row = db.get(RequestLog, uuid.UUID(resp_bad.json()["error"]["request_id"]))
        assert row is not None
        assert row.status == "failed"
        assert row.error_code == "provider_http_error"
        assert row.routing_decision is not None


def test_invalid_request_bodies_and_non_uuid_request_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation errors (422), stream=true (400), model='auto' (400), and non-UUID X-Request-ID work cleanly."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
        return httpx.Response(
            200,
            json={"model": "llama3.2:1b", "message": {"role": "assistant", "content": "ok"}},
        )

    client, session_factory = _build_gateway_client(monkeypatch, httpx.MockTransport(handler))

    # Empty messages -> 422
    r_empty = client.post(
        "/api/v1/chat/completions",
        json={"model": "llama3.2:1b", "messages": []},
    )
    assert r_empty.status_code == 422
    assert r_empty.json()["error"]["code"] == "validation_error"

    # Invalid temperature -> 422
    r_temp = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "llama3.2:1b",
            "messages": [{"role": "user", "content": "hi"}],
            "temperature": 9.9,
        },
    )
    assert r_temp.status_code == 422

    # stream=true -> 400
    r_stream = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "llama3.2:1b",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
    )
    assert r_stream.status_code == 400

    # Invalid routing_policy with model='auto' -> 400
    r_bad_policy = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "auto",
            "messages": [{"role": "user", "content": "hi"}],
            "metadata": {"routing_policy": "nonexistent_policy"},
        },
    )
    assert r_bad_policy.status_code == 400

    # model='auto' with adaptive policy -> 200
    r_auto = client.post(
        "/api/v1/chat/completions",
        json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r_auto.status_code == 200
    assert r_auto.json()["routing"]["policy_name"] == "adaptive"

    # Non-UUID X-Request-ID preserved as correlation metadata while DB stores canonical UUID
    r_non_uuid = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-ID": "external-trace-99"},
        json={"model": "llama3.2:1b", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r_non_uuid.status_code == 200
    db_uuid = uuid.UUID(r_non_uuid.json()["id"])
    with session_factory() as db:
        row = db.get(RequestLog, db_uuid)
        assert row is not None
        assert row.request_metadata["client_request_id"] == "external-trace-99"

    # Swagger / OpenAPI schema includes /api/v1/chat/completions
    openapi = client.get("/openapi.json").json()
    post_spec = openapi["paths"]["/api/v1/chat/completions"]["post"]
    assert "200" in post_spec["responses"]
    assert "404" in post_spec["responses"]
    assert "504" in post_spec["responses"]


@pytest.mark.integration
def test_live_chat_completion_with_docker_ollama() -> None:
    """Integration test calling POST /api/v1/chat/completions against live Docker Ollama."""
    ollama_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    try:
        probe = httpx.get(f"{ollama_url}/api/tags", timeout=2.0)
    except httpx.HTTPError:
        pytest.skip(f"Live Ollama service is not reachable at {ollama_url}")

    if probe.status_code != 200:
        pytest.skip(f"Live Ollama returned HTTP {probe.status_code}")

    session_factory = _create_test_session_factory()
    _seed_models(session_factory)
    settings = Settings(
        _env_file=None,
        database_url="",
        ollama_base_url=ollama_url,
        rate_limit_enabled=False,
    )

    def _override_get_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app = create_app(settings)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)

    req_id = str(uuid.uuid4())
    resp = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-ID": req_id},
        json={
            "model": "llama3.2:1b",
            "messages": [{"role": "user", "content": "Reply with one word: pong"}],
            "temperature": 0.0,
            "max_tokens": 16,
            "metadata": {"suite": "phase4-integration"},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == req_id
    assert body["model"] == "llama3.2:1b"
    assert body["provider"] == "ollama"
    assert body["status"] == "succeeded"
    assert len(body["choices"][0]["message"]["content"].strip()) > 0
    assert body["usage"] is not None

    with session_factory() as db:
        row = db.get(RequestLog, uuid.UUID(req_id))
        assert row is not None
        assert row.status == "succeeded"
        assert row.routing_decision is not None
        assert row.routing_decision.request_id == uuid.UUID(req_id)
