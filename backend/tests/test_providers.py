"""Unit tests for provider abstraction, OllamaProvider, ProviderFactory, and validation."""

import json
import sqlite3

import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.exceptions import (
    BadRequestError,
    ModelDisabledError,
    ModelUnavailableError,
    NotFoundError,
    ProviderConnectionError,
    ProviderTimeoutError,
    UnsupportedProviderError,
)
from app.database.base import Base
from app.models import ModelConfig
from app.providers import LLMProvider, OllamaProvider, ProviderFactory
from app.schemas.provider import (
    ProviderGenerationRequest,
    ProviderGenerationResponse,
    ProviderHealthStatus,
    ProviderMessage,
    ProviderModelInfo,
)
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


def _sample_request(model: str = "llama3.2:1b") -> ProviderGenerationRequest:
    return ProviderGenerationRequest(
        request_id="req-phase3-001",
        model=model,
        messages=[
            ProviderMessage(role="system", content="You are concise."),
            ProviderMessage(role="user", content="Reply with OK."),
        ],
        temperature=0.2,
        max_tokens=32,
        top_p=0.9,
        stop=["\n"],
    )


def test_provider_interface_is_abstract_and_extensible() -> None:
    """LLMProvider ABC cannot be instantiated directly, and custom adapters plug into ProviderFactory."""
    with pytest.raises(TypeError):
        LLMProvider()  # type: ignore[abstract]

    class StubProvider(LLMProvider):
        @property
        def provider_name(self) -> str:
            return "stub"

        async def generate(self, request: ProviderGenerationRequest) -> ProviderGenerationResponse:
            return ProviderGenerationResponse(
                request_id=request.request_id,
                provider="stub",
                model=request.model,
                content="stub-ok",
                latency_ms=1,
                status="succeeded",
            )

        async def health_check(self) -> ProviderHealthStatus:
            return ProviderHealthStatus(provider="stub", healthy=True, latency_ms=1, models_available=0)

        async def list_models(self) -> list[ProviderModelInfo]:
            return []

    factory = ProviderFactory(Settings(_env_file=None, database_url=""))
    factory.register("stub", lambda _cfg, _url: StubProvider())
    resolved = factory.get_provider("stub")
    assert resolved.provider_name == "stub"
    assert "ollama" in factory.supported_providers()
    assert "stub" in factory.supported_providers()


def test_provider_factory_selection_and_unknown_provider() -> None:
    """ProviderFactory resolves Ollama with config or per-model base_url and rejects unknown providers."""
    settings = Settings(
        _env_file=None,
        database_url="",
        ollama_base_url="http://ollama:11434",
        provider_connect_timeout_seconds=3.0,
        provider_request_timeout_seconds=45.0,
    )
    factory = ProviderFactory(settings)

    default_provider = factory.get_provider("ollama")
    assert isinstance(default_provider, OllamaProvider)
    assert default_provider.base_url == "http://ollama:11434"

    model_cfg = ModelConfig(
        name="custom-ollama",
        provider="ollama",
        provider_model_name="llama3.2:1b",
        base_url="http://custom-ollama:11434/",
    )
    custom_provider = factory.from_model_config(model_cfg)
    assert isinstance(custom_provider, OllamaProvider)
    assert custom_provider.base_url == "http://custom-ollama:11434"

    with pytest.raises(UnsupportedProviderError):
        factory.get_provider("unknown-cloud-api")


@pytest.mark.anyio
async def test_ollama_successful_generation_and_token_extraction() -> None:
    """OllamaProvider sends expected /api/chat payload, measures latency, and extracts token counts."""
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "llama3.2:1b",
                "message": {"role": "assistant", "content": "OK"},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 14,
                "eval_count": 3,
            },
        )

    provider = OllamaProvider(
        base_url="http://ollama:11434",
        transport=httpx.MockTransport(handler),
    )
    result = await provider.generate(_sample_request())

    assert captured["method"] == "POST"
    assert captured["url"] == "http://ollama:11434/api/chat"
    assert captured["body"] == {
        "model": "llama3.2:1b",
        "messages": [
            {"role": "system", "content": "You are concise."},
            {"role": "user", "content": "Reply with OK."},
        ],
        "stream": False,
        "options": {
            "temperature": 0.2,
            "top_p": 0.9,
            "num_predict": 32,
            "stop": ["\n"],
        },
    }
    assert result.request_id == "req-phase3-001"
    assert result.provider == "ollama"
    assert result.model == "llama3.2:1b"
    assert result.content == "OK"
    assert result.status == "succeeded"
    assert result.finish_reason == "stop"
    assert result.latency_ms >= 0
    assert result.error is None
    assert result.usage is not None
    assert result.usage.prompt_tokens == 14
    assert result.usage.completion_tokens == 3
    assert result.usage.total_tokens == 17


@pytest.mark.anyio
async def test_ollama_does_not_fabricate_missing_token_counts() -> None:
    """When Ollama omits token counts or returns partial counts, missing fields remain None."""

    def handler_no_tokens(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"model": "llama3.2:1b", "message": {"role": "assistant", "content": "Hi"}},
        )

    p1 = OllamaProvider(transport=httpx.MockTransport(handler_no_tokens))
    res1 = await p1.generate(_sample_request())
    assert res1.status == "succeeded"
    assert res1.usage is None

    def handler_partial_tokens(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "llama3.2:1b",
                "message": {"role": "assistant", "content": "Hi"},
                "eval_count": 5,
            },
        )

    p2 = OllamaProvider(transport=httpx.MockTransport(handler_partial_tokens))
    res2 = await p2.generate(_sample_request())
    assert res2.usage is not None
    assert res2.usage.prompt_tokens is None
    assert res2.usage.completion_tokens == 5
    assert res2.usage.total_tokens is None


@pytest.mark.anyio
async def test_ollama_timeout_connection_and_invalid_responses() -> None:
    """OllamaProvider normalizes timeouts, connection errors, HTTP errors, and malformed payloads."""

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out", request=request)

    p_timeout = OllamaProvider(transport=httpx.MockTransport(timeout_handler))
    res_timeout = await p_timeout.generate(_sample_request())
    assert res_timeout.status == "timed_out"
    assert res_timeout.error is not None
    assert res_timeout.error.code == "provider_timeout"
    assert res_timeout.error.status_code == 504
    assert res_timeout.error.retryable is True
    with pytest.raises(ProviderTimeoutError):
        await p_timeout.list_models()

    def connect_error_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    p_conn = OllamaProvider(transport=httpx.MockTransport(connect_error_handler))
    res_conn = await p_conn.generate(_sample_request())
    assert res_conn.status == "failed"
    assert res_conn.error is not None
    assert res_conn.error.code == "provider_unavailable"
    assert res_conn.error.status_code == 503
    with pytest.raises(ProviderConnectionError):
        await p_conn.list_models()
    health = await p_conn.health_check()
    assert health.healthy is False

    def bad_json_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{not-valid-json")

    p_bad_json = OllamaProvider(transport=httpx.MockTransport(bad_json_handler))
    res_bad_json = await p_bad_json.generate(_sample_request())
    assert res_bad_json.status == "failed"
    assert res_bad_json.error is not None
    assert res_bad_json.error.code == "provider_bad_response"

    def missing_content_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"model": "llama3.2:1b", "message": {}})

    p_missing = OllamaProvider(transport=httpx.MockTransport(missing_content_handler))
    res_missing = await p_missing.generate(_sample_request())
    assert res_missing.status == "failed"
    assert res_missing.error is not None
    assert res_missing.error.code == "provider_bad_response"

    def http_404_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model 'missing:1b' not found"})

    p_404 = OllamaProvider(transport=httpx.MockTransport(http_404_handler))
    res_404 = await p_404.generate(_sample_request("missing:1b"))
    assert res_404.status == "failed"
    assert res_404.error is not None
    assert res_404.error.code == "model_unavailable"
    assert "missing:1b" in res_404.error.message

    with pytest.raises(BadRequestError):
        await p_timeout.generate(
            ProviderGenerationRequest(
                model="llama3.2:1b",
                messages=[ProviderMessage(role="user", content="Hi")],
                stream=True,
            )
        )


@pytest.mark.anyio
async def test_provider_service_validation_missing_disabled_and_success() -> None:
    """ProviderService enforces registered, enabled, and provider-available checks before generation."""
    session_factory = _create_test_session_factory()
    with session_factory() as db:
        db.add(
            ModelConfig(
                name="llama3.2:1b",
                provider="ollama",
                provider_model_name="llama3.2:1b",
                enabled=True,
            )
        )
        db.add(
            ModelConfig(
                name="disabled-llama",
                provider="ollama",
                provider_model_name="llama3.2:1b",
                enabled=False,
            )
        )
        db.commit()

        settings = Settings(_env_file=None, database_url="")

        # 1. Unregistered model -> NotFoundError
        factory_ok = ProviderFactory(settings)
        svc_ok = ProviderService(db, settings, factory=factory_ok)
        with pytest.raises(NotFoundError):
            await svc_ok.generate_with_model(_sample_request("unregistered:latest"))

        # 2. Disabled model -> ModelDisabledError
        with pytest.raises(ModelDisabledError):
            await svc_ok.generate_with_model(_sample_request("disabled-llama"))

        # 3. Registered & enabled, but missing from Ollama /api/tags -> ModelUnavailableError
        def handler_missing_tag(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"models": []})

        factory_missing = ProviderFactory(settings)
        factory_missing.register(
            "ollama",
            lambda _cfg, _url: OllamaProvider(transport=httpx.MockTransport(handler_missing_tag)),
        )
        svc_missing = ProviderService(db, settings, factory=factory_missing)
        with pytest.raises(ModelUnavailableError):
            await svc_missing.generate_with_model(_sample_request("llama3.2:1b"))

        # 4. Registered, enabled, and present -> calls /api/chat and updates provider_health
        def handler_live(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "llama3.2:1b"}]})
            return httpx.Response(
                200,
                json={
                    "model": "llama3.2:1b",
                    "message": {"role": "assistant", "content": "Hello!"},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 9,
                    "eval_count": 2,
                },
            )

        factory_live = ProviderFactory(settings)
        factory_live.register(
            "ollama",
            lambda _cfg, _url: OllamaProvider(transport=httpx.MockTransport(handler_live)),
        )
        svc_live = ProviderService(db, settings, factory=factory_live)
        result = await svc_live.generate_with_model(_sample_request("llama3.2:1b"))
        assert result.status == "succeeded"
        assert result.content == "Hello!"
        assert result.usage is not None
        assert result.usage.total_tokens == 11
