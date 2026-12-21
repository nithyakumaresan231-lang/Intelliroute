"""Ollama LLM provider adapter using HTTPX."""

import time
from typing import Any

import httpx

from app.core.exceptions import (
    BadRequestError,
    ProviderBadResponseError,
    ProviderConnectionError,
    ProviderTimeoutError,
)
from app.core.logging import get_logger
from app.providers.base import LLMProvider
from app.schemas.provider import (
    ProviderErrorInfo,
    ProviderGenerationRequest,
    ProviderGenerationResponse,
    ProviderHealthStatus,
    ProviderModelInfo,
    ProviderTokenUsage,
)

logger = get_logger(__name__)


def _extract_non_negative_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _extract_ollama_error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, dict) and isinstance(data.get("error"), str) and data["error"].strip():
            return data["error"].strip()[:300]
    except ValueError:
        pass
    return f"Ollama returned HTTP {response.status_code}."


class OllamaProvider(LLMProvider):
    """HTTPX-based adapter for the Ollama REST API (non-streaming)."""

    def __init__(
        self,
        *,
        base_url: str = "http://ollama:11434",
        connect_timeout: float = 5.0,
        request_timeout: float = 60.0,
        health_timeout: float = 2.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("Ollama base_url must not be empty")
        self._base_url = base_url.rstrip("/")
        self._connect_timeout = connect_timeout
        self._request_timeout = request_timeout
        self._health_timeout = health_timeout
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def base_url(self) -> str:
        return self._base_url

    def _build_client(self, *, request_timeout: float) -> httpx.AsyncClient:
        timeout = httpx.Timeout(timeout=request_timeout, connect=self._connect_timeout)
        kwargs: dict[str, Any] = {"timeout": timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    async def list_models(self) -> list[ProviderModelInfo]:
        """List models currently present in Ollama via GET /api/tags."""
        url = f"{self._base_url}/api/tags"
        try:
            async with self._build_client(request_timeout=self._health_timeout) as client:
                response = await client.get(url)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Timed out querying Ollama model inventory.") from exc
        except httpx.RequestError as exc:
            raise ProviderConnectionError(
                f"Failed to connect to Ollama ({type(exc).__name__})."
            ) from exc

        if response.status_code != 200:
            raise ProviderBadResponseError(
                _extract_ollama_error_message(response),
                details={"status_code": response.status_code},
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderBadResponseError("Ollama returned non-JSON inventory response.") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
            raise ProviderBadResponseError("Ollama inventory payload missing 'models' list.")

        models: list[ProviderModelInfo] = []
        for item in payload["models"]:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                raise ProviderBadResponseError("Ollama inventory entry missing model 'name'.")
            models.append(
                ProviderModelInfo(
                    name=item["name"],
                    size_bytes=_extract_non_negative_int(item.get("size")),
                    digest=item.get("digest") if isinstance(item.get("digest"), str) else None,
                    details=item.get("details") if isinstance(item.get("details"), dict) else {},
                )
            )
        return models

    async def health_check(self) -> ProviderHealthStatus:
        """Check Ollama reachability and model count without mutating state."""
        started = time.perf_counter()
        try:
            models = await self.list_models()
            latency_ms = max(0, round((time.perf_counter() - started) * 1000))
            return ProviderHealthStatus(
                provider=self.provider_name,
                healthy=True,
                latency_ms=latency_ms,
                models_available=len(models),
            )
        except Exception as exc:
            latency_ms = max(0, round((time.perf_counter() - started) * 1000))
            return ProviderHealthStatus(
                provider=self.provider_name,
                healthy=False,
                latency_ms=latency_ms,
                error=str(exc)[:300],
            )

    async def generate(
        self,
        request: ProviderGenerationRequest,
    ) -> ProviderGenerationResponse:
        """Execute non-streaming chat completion via Ollama POST /api/chat."""
        if request.stream:
            raise BadRequestError("Streaming responses are not supported yet.")

        options: dict[str, Any] = {}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.top_p is not None:
            options["top_p"] = request.top_p
        if request.max_tokens is not None:
            options["num_predict"] = request.max_tokens
        if request.stop:
            options["stop"] = request.stop

        body: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": False,
        }
        if options:
            body["options"] = options

        url = f"{self._base_url}/api/chat"
        started = time.perf_counter()
        try:
            async with self._build_client(request_timeout=self._request_timeout) as client:
                response = await client.post(url, json=body)
        except httpx.TimeoutException as exc:
            latency_ms = max(0, round((time.perf_counter() - started) * 1000))
            logger.warning(
                "Ollama generation request timed out",
                extra={"model": request.model, "latency_ms": latency_ms, "error_type": type(exc).__name__},
            )
            return ProviderGenerationResponse(
                request_id=request.request_id,
                provider=self.provider_name,
                model=request.model,
                latency_ms=latency_ms,
                status="timed_out",
                error=ProviderErrorInfo(
                    code="provider_timeout",
                    message="Ollama generation request timed out.",
                    retryable=True,
                    status_code=504,
                ),
            )
        except httpx.RequestError as exc:
            latency_ms = max(0, round((time.perf_counter() - started) * 1000))
            logger.warning(
                "Ollama generation connection failed",
                extra={"model": request.model, "latency_ms": latency_ms, "error_type": type(exc).__name__},
            )
            return ProviderGenerationResponse(
                request_id=request.request_id,
                provider=self.provider_name,
                model=request.model,
                latency_ms=latency_ms,
                status="failed",
                error=ProviderErrorInfo(
                    code="provider_unavailable",
                    message=f"Unable to reach Ollama ({type(exc).__name__}).",
                    retryable=True,
                    status_code=503,
                ),
            )

        latency_ms = max(0, round((time.perf_counter() - started) * 1000))

        if response.status_code != 200:
            err_msg = _extract_ollama_error_message(response)
            if response.status_code == 404:
                err_code = "model_unavailable"
                err_status = 503
                retryable = False
            elif response.status_code >= 500:
                err_code = "provider_http_error"
                err_status = 502
                retryable = True
            else:
                err_code = "provider_http_error"
                err_status = response.status_code
                retryable = False

            return ProviderGenerationResponse(
                request_id=request.request_id,
                provider=self.provider_name,
                model=request.model,
                latency_ms=latency_ms,
                status="failed",
                error=ProviderErrorInfo(
                    code=err_code,
                    message=err_msg,
                    retryable=retryable,
                    status_code=err_status,
                ),
            )

        try:
            payload = response.json()
        except ValueError:
            return ProviderGenerationResponse(
                request_id=request.request_id,
                provider=self.provider_name,
                model=request.model,
                latency_ms=latency_ms,
                status="failed",
                error=ProviderErrorInfo(
                    code="provider_bad_response",
                    message="Ollama returned non-JSON generation payload.",
                    retryable=False,
                    status_code=502,
                ),
            )

        if not isinstance(payload, dict):
            return ProviderGenerationResponse(
                request_id=request.request_id,
                provider=self.provider_name,
                model=request.model,
                latency_ms=latency_ms,
                status="failed",
                error=ProviderErrorInfo(
                    code="provider_bad_response",
                    message="Ollama generation payload must be a JSON object.",
                    retryable=False,
                    status_code=502,
                ),
            )

        if isinstance(payload.get("error"), str) and payload["error"].strip():
            return ProviderGenerationResponse(
                request_id=request.request_id,
                provider=self.provider_name,
                model=request.model,
                latency_ms=latency_ms,
                status="failed",
                error=ProviderErrorInfo(
                    code="provider_bad_response",
                    message=payload["error"].strip()[:300],
                    retryable=False,
                    status_code=502,
                ),
            )

        message_obj = payload.get("message")
        if not isinstance(message_obj, dict) or not isinstance(message_obj.get("content"), str):
            return ProviderGenerationResponse(
                request_id=request.request_id,
                provider=self.provider_name,
                model=request.model,
                latency_ms=latency_ms,
                status="failed",
                error=ProviderErrorInfo(
                    code="provider_bad_response",
                    message="Ollama response missing valid 'message.content' string.",
                    retryable=False,
                    status_code=502,
                ),
            )

        prompt_tokens = _extract_non_negative_int(payload.get("prompt_eval_count"))
        completion_tokens = _extract_non_negative_int(payload.get("eval_count"))
        usage: ProviderTokenUsage | None = None
        if prompt_tokens is not None or completion_tokens is not None:
            total_tokens = (
                prompt_tokens + completion_tokens
                if prompt_tokens is not None and completion_tokens is not None
                else None
            )
            usage = ProviderTokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
            )

        finish_reason = payload.get("done_reason")
        if not isinstance(finish_reason, str) or not finish_reason:
            finish_reason = None

        return ProviderGenerationResponse(
            request_id=request.request_id,
            provider=self.provider_name,
            model=payload.get("model") if isinstance(payload.get("model"), str) else request.model,
            content=message_obj["content"],
            usage=usage,
            latency_ms=latency_ms,
            status="succeeded",
            finish_reason=finish_reason,
            error=None,
        )
