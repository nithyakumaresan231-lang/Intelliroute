"""Integration smoke test against the live Docker Ollama service."""

import os

import httpx
import pytest

from app.providers.ollama import OllamaProvider
from app.schemas.provider import ProviderGenerationRequest, ProviderMessage


def _resolve_ollama_url() -> str:
    return os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")


@pytest.mark.integration
@pytest.mark.anyio
async def test_live_ollama_list_and_generate_llama3_2_1b() -> None:
    """Verify real Ollama service lists llama3.2:1b and returns a normalized generation."""
    base_url = _resolve_ollama_url()
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            probe = await client.get(f"{base_url}/api/tags")
    except httpx.HTTPError:
        pytest.skip(f"Live Ollama service is not reachable at {base_url}")

    if probe.status_code != 200:
        pytest.skip(f"Live Ollama service returned HTTP {probe.status_code}")

    provider = OllamaProvider(
        base_url=base_url,
        connect_timeout=5.0,
        request_timeout=60.0,
        health_timeout=5.0,
    )

    health = await provider.health_check()
    assert health.healthy is True
    assert health.models_available is not None and health.models_available >= 1

    models = await provider.list_models()
    assert any(m.name == "llama3.2:1b" for m in models)

    request = ProviderGenerationRequest(
        model="llama3.2:1b",
        messages=[ProviderMessage(role="user", content="Reply with one word: pong")],
        temperature=0.0,
        max_tokens=16,
    )
    response = await provider.generate(request)
    assert response.status == "succeeded"
    assert response.provider == "ollama"
    assert response.model == "llama3.2:1b"
    assert response.content is not None and len(response.content.strip()) > 0
    assert response.latency_ms >= 0
    assert response.error is None
    assert response.usage is not None
    assert response.usage.prompt_tokens is not None
    assert response.usage.completion_tokens is not None
