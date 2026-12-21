"""Unified gateway orchestration service with retry, circuit breaker, and fallback."""

import time
from typing import Any
import uuid

import httpx
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    BadRequestError,
    CircuitBreakerOpenError,
    ModelUnavailableError,
    NoEligibleModelError,
    ProviderBadResponseError,
    ProviderConnectionError,
    ProviderTimeoutError,
)
from app.core.logging import get_logger
from app.database.repositories import (
    ModelConfigRepository,
    RequestLogRepository,
    RoutingDecisionRepository,
)
from app.models.model_config import ModelConfig
from app.providers.base import LLMProvider
from app.providers.factory import ProviderFactory
from app.reliability import CircuitBreakerManager, RetryExecutor
from app.routing.engine import RoutingEngine, RoutingOutcome
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionMessage,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionRoutingInfo,
    ChatCompletionUsage,
)
from app.schemas.provider import (
    ProviderGenerationRequest,
    ProviderGenerationResponse,
    ProviderMessage,
)
from app.services.provider_service import ProviderService

logger = get_logger(__name__)

EXPLICIT_POLICY_NAME = "explicit"
EXPLICIT_POLICY_VERSION = "v1"


def resolve_canonical_request_uuid(raw_request_id: str | None) -> tuple[uuid.UUID, str | None]:
    """Convert raw request ID into a UUID, preserving non-UUID IDs as correlation metadata."""
    if raw_request_id:
        try:
            return uuid.UUID(raw_request_id), None
        except ValueError:
            return uuid.uuid4(), raw_request_id
    return uuid.uuid4(), None


def _build_safe_metadata(
    payload: ChatCompletionRequest,
    client_request_id: str | None,
) -> dict[str, Any]:
    """Build safe request_metadata without storing raw prompts or responses."""
    meta: dict[str, Any] = {
        "user_metadata": dict(payload.metadata or {}),
        "message_count": len(payload.messages),
        "has_system_message": any(msg.role == "system" for msg in payload.messages),
        "stream": False,
    }
    if client_request_id:
        meta["client_request_id"] = client_request_id
    return meta


def _map_generation_failure_to_exception(
    gen_resp: ProviderGenerationResponse,
) -> AppError:
    err = gen_resp.error
    code = err.code if err else "provider_error"
    message = err.message if err else "Provider generation failed."

    if gen_resp.status == "timed_out" or code == "provider_timeout":
        return ProviderTimeoutError(message, details={"model": gen_resp.model})
    if code == "provider_unavailable":
        return ProviderConnectionError(message, details={"model": gen_resp.model})
    if code == "model_unavailable":
        return ModelUnavailableError(message, details={"model": gen_resp.model})
    if code == "provider_bad_response":
        return ProviderBadResponseError(message, details={"model": gen_resp.model})
    return AppError(
        message,
        status_code=(err.status_code if err and err.status_code else 502),
        code=code,
        details={"model": gen_resp.model},
    )


def _map_transport_exception(exc: BaseException, model_name: str) -> AppError:
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, httpx.TimeoutException):
        return ProviderTimeoutError(
            "Provider generation request timed out.",
            details={"model": model_name},
        )
    if isinstance(exc, httpx.RequestError):
        return ProviderConnectionError(
            f"Unable to reach provider ({type(exc).__name__}).",
            details={"model": model_name},
        )
    return ProviderBadResponseError(
        f"Unexpected provider failure ({type(exc).__name__}).",
        details={"model": model_name},
    )


class GatewayService:
    """Orchestrates unified chat completions with reliability controls and DB persistence."""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        *,
        provider_factory: ProviderFactory | None = None,
        provider_service: ProviderService | None = None,
        routing_engine: RoutingEngine | None = None,
        circuit_breaker: CircuitBreakerManager | None = None,
        retry_executor: RetryExecutor | None = None,
    ) -> None:
        self._db = db
        self._settings = settings
        self._factory = provider_factory or ProviderFactory(settings)
        self._models = ModelConfigRepository(db)
        self._request_logs = RequestLogRepository(db)
        self._routing_decisions = RoutingDecisionRepository(db)
        self._provider_service = provider_service or ProviderService(
            db,
            settings,
            factory=self._factory,
        )
        self._routing_engine = routing_engine or RoutingEngine()
        self._circuit_breaker = circuit_breaker or CircuitBreakerManager.from_settings(settings)
        self._retry_executor = retry_executor or RetryExecutor.from_settings(settings)

    def _persist_outcome(
        self,
        *,
        request_uuid: uuid.UUID,
        status: str,
        requested_model: str,
        model_config: ModelConfig | None,
        policy_name: str,
        policy_version: str,
        safe_metadata: dict[str, Any],
        explanation: str,
        decision_trace: dict[str, Any],
        persist_decision: bool = False,
        latency_ms: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        self._request_logs.create(
            request_id=request_uuid,
            status=status,
            requested_model=requested_model,
            selected_model=model_config.name if model_config else None,
            provider=model_config.provider if model_config else None,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            error_code=error_code,
            error_message=error_message,
            request_metadata=safe_metadata,
            policy_name=policy_name,
            policy_version=policy_version,
        )
        if model_config is not None or persist_decision:
            self._routing_decisions.create(
                request_id=request_uuid,
                policy_name=policy_name,
                policy_version=policy_version,
                selected_model_id=model_config.id if model_config else None,
                explanation=explanation,
                decision_trace=decision_trace,
            )
        self._db.commit()

    async def _execute_with_retry_and_circuit(
        self,
        *,
        model_config: ModelConfig,
        provider: LLMProvider,
        provider_request: ProviderGenerationRequest,
    ) -> tuple[ProviderGenerationResponse, int, list[float]]:
        """Run provider.generate() guarded by CircuitBreakerManager and RetryExecutor."""
        self._circuit_breaker.acquire_or_raise(
            self._db,
            model_config.provider,
            model_config.name,
        )
        outcome_recorded = False
        try:
            retry_outcome = await self._retry_executor.execute(
                lambda: provider.generate(provider_request),
                model=model_config.name,
                provider=model_config.provider,
                total_timeout_seconds=self._settings.provider_request_timeout_seconds,
            )
            gen_resp = retry_outcome.response.model_copy(
                update={"model": model_config.name}
            )
            if gen_resp.status == "succeeded" and gen_resp.content is not None:
                self._circuit_breaker.record_success(
                    self._db,
                    model_config.provider,
                    model_config.name,
                    latency_ms=gen_resp.latency_ms,
                )
                outcome_recorded = True
            else:
                err_code = gen_resp.error.code if gen_resp.error else gen_resp.status
                self._circuit_breaker.record_failure(
                    self._db,
                    model_config.provider,
                    model_config.name,
                    latency_ms=gen_resp.latency_ms,
                    error_code=err_code,
                )
                outcome_recorded = True
            return gen_resp, retry_outcome.attempts, retry_outcome.retry_delays_seconds
        except (
            ProviderTimeoutError,
            ProviderConnectionError,
            httpx.TimeoutException,
            httpx.RequestError,
        ) as exc:
            mapped = _map_transport_exception(exc, model_config.name)
            self._circuit_breaker.record_failure(
                self._db,
                model_config.provider,
                model_config.name,
                error_code=mapped.code,
            )
            outcome_recorded = True
            raise mapped from exc
        finally:
            if not outcome_recorded:
                self._circuit_breaker.release_abandoned_trial(
                    model_config.provider,
                    model_config.name,
                )

    async def complete_chat(
        self,
        payload: ChatCompletionRequest,
        *,
        raw_request_id: str | None = None,
    ) -> ChatCompletionResponse:
        """Validate, route (when model='auto') or resolve explicit model, invoke, and persist."""
        request_uuid, client_request_id = resolve_canonical_request_uuid(raw_request_id)
        request_id_str = str(request_uuid)
        safe_metadata = _build_safe_metadata(payload, client_request_id)

        if payload.stream:
            self._persist_outcome(
                request_uuid=request_uuid,
                status="failed",
                requested_model=payload.model,
                model_config=None,
                policy_name=EXPLICIT_POLICY_NAME,
                policy_version=EXPLICIT_POLICY_VERSION,
                safe_metadata=safe_metadata,
                explanation="Streaming requested before streaming support is enabled.",
                decision_trace={"mode": "validation", "routing_applied": False},
                error_code="bad_request",
                error_message="Streaming responses are not supported yet.",
            )
            raise BadRequestError(
                "Streaming responses are not supported yet.",
                details={"stream": True},
            )

        if payload.model.strip().lower() == "auto":
            return await self._complete_auto_routed(
                payload=payload,
                request_uuid=request_uuid,
                request_id_str=request_id_str,
                safe_metadata=safe_metadata,
            )

        return await self._complete_explicit(
            payload=payload,
            request_uuid=request_uuid,
            request_id_str=request_id_str,
            safe_metadata=safe_metadata,
        )

    async def _complete_auto_routed(
        self,
        *,
        payload: ChatCompletionRequest,
        request_uuid: uuid.UUID,
        request_id_str: str,
        safe_metadata: dict[str, Any],
        initial_excluded: set[str] | None = None,
        initial_failures: list[dict[str, Any]] | None = None,
        original_model_name: str | None = None,
    ) -> ChatCompletionResponse:
        policy_override = None
        if payload.metadata:
            raw_policy = payload.metadata.get("routing_policy")
            if isinstance(raw_policy, str) and raw_policy.strip():
                policy_override = raw_policy.strip()

        allow_fallback = self._settings.fallback_enabled_for_auto
        if payload.metadata and "allow_fallback" in payload.metadata:
            allow_fallback = bool(payload.metadata["allow_fallback"])

        max_model_attempts = self._settings.fallback_max_attempts if allow_fallback else 1
        excluded_models: set[str] = set(initial_excluded or set())
        fallback_attempts: list[dict[str, Any]] = list(initial_failures or [])
        original_outcome: RoutingOutcome | None = None
        last_outcome: RoutingOutcome | None = None
        last_error: AppError | None = None
        last_latency_ms: int | None = None

        for attempt_idx in range(1, max_model_attempts + 1):
            try:
                outcome: RoutingOutcome = await self._routing_engine.route(
                    db=self._db,
                    settings=self._settings,
                    factory=self._factory,
                    messages=payload.messages,
                    metadata=payload.metadata,
                    max_tokens=payload.max_tokens,
                    policy_override=policy_override,
                    excluded_models=excluded_models,
                    circuit_breaker=self._circuit_breaker,
                )
            except NoEligibleModelError as exc:
                details = exc.details if isinstance(exc.details, dict) else {}
                policy_name = str(
                    details.get("policy_name")
                    or (policy_override or self._settings.default_routing_policy)
                )
                policy_version = str(details.get("policy_version") or "v1")
                if fallback_attempts:
                    orig_name = original_model_name or (
                        original_outcome.selected_model.name
                        if original_outcome is not None
                        else fallback_attempts[0]["model"]
                    )
                    exhausted_msg = (
                        f"Primary model '{orig_name}' failed and all eligible fallback "
                        f"candidates were exhausted ({len(fallback_attempts)} attempt(s) failed)."
                    )
                    meta_with_fallback = {
                        **safe_metadata,
                        "fallback_used": True,
                        "original_model": orig_name,
                        "fallback_attempts_count": len(fallback_attempts),
                    }
                    self._persist_outcome(
                        request_uuid=request_uuid,
                        status="failed",
                        requested_model=payload.model,
                        model_config=(
                            last_outcome.selected_model if last_outcome is not None else None
                        ),
                        policy_name=policy_name,
                        policy_version=policy_version,
                        safe_metadata=meta_with_fallback,
                        explanation=exhausted_msg,
                        decision_trace={
                            "mode": "policy_routing",
                            "routing_applied": True,
                            "original_model": orig_name,
                            "fallback_used": True,
                            "fallback_attempts": fallback_attempts,
                            "final_outcome": "fallback_exhausted",
                            **details,
                        },
                        persist_decision=True,
                        latency_ms=last_latency_ms,
                        error_code="fallback_exhausted",
                        error_message=exhausted_msg,
                    )
                    logger.warning(
                        "Fallback candidates exhausted",
                        extra={
                            "original_model": orig_name,
                            "fallback_attempts": len(fallback_attempts),
                        },
                    )
                    raise NoEligibleModelError(
                        exhausted_msg,
                        details={
                            "original_model": orig_name,
                            "fallback_attempts": fallback_attempts,
                            **details,
                        },
                    ) from exc

                self._persist_outcome(
                    request_uuid=request_uuid,
                    status="failed",
                    requested_model=payload.model,
                    model_config=None,
                    policy_name=policy_name,
                    policy_version=policy_version,
                    safe_metadata=safe_metadata,
                    explanation=exc.message,
                    decision_trace={
                        "mode": "policy_routing",
                        "routing_applied": True,
                        **details,
                    },
                    persist_decision=True,
                    error_code=exc.code,
                    error_message=exc.message,
                )
                raise
            except AppError as exc:
                self._persist_outcome(
                    request_uuid=request_uuid,
                    status="failed",
                    requested_model=payload.model,
                    model_config=None,
                    policy_name=policy_override or self._settings.default_routing_policy,
                    policy_version="v1",
                    safe_metadata=safe_metadata,
                    explanation=exc.message,
                    decision_trace={
                        "mode": "policy_routing",
                        "routing_applied": False,
                        "error_code": exc.code,
                    },
                    persist_decision=True,
                    error_code=exc.code,
                    error_message=exc.message,
                )
                raise

            if original_outcome is None:
                original_outcome = outcome
            last_outcome = outcome
            selected_model = outcome.selected_model
            provider_request = ProviderGenerationRequest(
                request_id=request_id_str,
                model=selected_model.provider_model_name,
                messages=[
                    ProviderMessage(role=m.role, content=m.content) for m in payload.messages
                ],
                temperature=payload.temperature,
                max_tokens=payload.max_tokens,
                top_p=payload.top_p,
                stop=payload.stop,
                stream=False,
            )

            try:
                gen_resp, retry_attempts, retry_delays = await self._execute_with_retry_and_circuit(
                    model_config=selected_model,
                    provider=outcome.provider,
                    provider_request=provider_request,
                )
            except AppError as exc:
                last_error = exc
                fallback_attempts.append(
                    {
                        "model": selected_model.name,
                        "provider": selected_model.provider,
                        "error_code": exc.code,
                        "error_message": exc.message,
                        "latency_ms": None,
                    }
                )
                excluded_models.add(selected_model.name)
                logger.warning(
                    "Model execution raised error during routed attempt",
                    extra={
                        "model": selected_model.name,
                        "provider": selected_model.provider,
                        "error_code": exc.code,
                        "attempt": attempt_idx,
                        "allow_fallback": allow_fallback,
                    },
                )
                if not allow_fallback or attempt_idx >= max_model_attempts:
                    break
                continue

            last_latency_ms = gen_resp.latency_ms
            if gen_resp.status == "succeeded" and gen_resp.content is not None:
                fallback_used = len(fallback_attempts) > 0
                orig_name = original_model_name or original_outcome.selected_model.name
                explanation = outcome.explanation
                if fallback_used:
                    explanation = (
                        f"Primary model '{orig_name}' failed "
                        f"({fallback_attempts[-1]['error_code']}); "
                        f"fallback selected '{selected_model.name}' via {outcome.policy_name} policy."
                    )
                    logger.info(
                        "Fallback model succeeded",
                        extra={
                            "original_model": orig_name,
                            "fallback_model": selected_model.name,
                            "fallback_attempts": len(fallback_attempts),
                            "retry_attempts": retry_attempts,
                            "latency_ms": gen_resp.latency_ms,
                        },
                    )

                trace = dict(outcome.decision_trace)
                trace.update(
                    {
                        "original_model": orig_name,
                        "fallback_used": fallback_used,
                        "fallback_attempts": fallback_attempts,
                        "retry_attempts": retry_attempts,
                        "retry_delays_seconds": retry_delays,
                        "final_outcome": "succeeded",
                    }
                )
                meta_to_store = {
                    **safe_metadata,
                    "retry_attempts": retry_attempts,
                    "fallback_used": fallback_used,
                }
                if fallback_used:
                    meta_to_store["original_model"] = orig_name
                    meta_to_store["fallback_model"] = selected_model.name

                input_tokens = gen_resp.usage.prompt_tokens if gen_resp.usage else None
                output_tokens = gen_resp.usage.completion_tokens if gen_resp.usage else None

                self._persist_outcome(
                    request_uuid=request_uuid,
                    status="succeeded",
                    requested_model=payload.model,
                    model_config=selected_model,
                    policy_name=outcome.policy_name,
                    policy_version=outcome.policy_version,
                    safe_metadata=meta_to_store,
                    explanation=explanation,
                    decision_trace=trace,
                    persist_decision=True,
                    latency_ms=gen_resp.latency_ms,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                )

                logger.info(
                    "Auto-routed chat completion succeeded",
                    extra={
                        "policy": outcome.policy_name,
                        "task_category": outcome.classification.category,
                        "model": gen_resp.model,
                        "provider": gen_resp.provider,
                        "latency_ms": gen_resp.latency_ms,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "fallback_used": fallback_used,
                    },
                )

                usage = (
                    ChatCompletionUsage(
                        prompt_tokens=gen_resp.usage.prompt_tokens,
                        completion_tokens=gen_resp.usage.completion_tokens,
                        total_tokens=gen_resp.usage.total_tokens,
                    )
                    if gen_resp.usage is not None
                    else None
                )
                return ChatCompletionResponse(
                    id=request_id_str,
                    created=int(time.time()),
                    model=gen_resp.model,
                    provider=gen_resp.provider,
                    status="succeeded",
                    latency_ms=gen_resp.latency_ms,
                    choices=[
                        ChatCompletionChoice(
                            index=0,
                            message=ChatCompletionMessage(content=gen_resp.content),
                            finish_reason=gen_resp.finish_reason,
                        )
                    ],
                    usage=usage,
                    routing=ChatCompletionRoutingInfo(
                        policy_name=outcome.policy_name,
                        policy_version=outcome.policy_version,
                        selected_model=gen_resp.model,
                        provider=gen_resp.provider,
                        explanation=explanation,
                        task_category=outcome.classification.category,
                        candidates_considered=outcome.candidates_considered,
                        excluded_candidates=[e.to_dict() for e in outcome.excluded_candidates],
                        scores=[s.to_trace_dict() for s in outcome.selection.scores],
                        fallback_used=fallback_used,
                        original_model=orig_name if fallback_used else None,
                        fallback_attempts=fallback_attempts or None,
                    ),
                )

            mapped_err = _map_generation_failure_to_exception(gen_resp)
            last_error = mapped_err
            fallback_attempts.append(
                {
                    "model": selected_model.name,
                    "provider": selected_model.provider,
                    "error_code": mapped_err.code,
                    "error_message": mapped_err.message,
                    "latency_ms": gen_resp.latency_ms,
                    "retry_attempts": retry_attempts,
                }
            )
            excluded_models.add(selected_model.name)
            logger.warning(
                "Candidate model failed generation; evaluating fallback",
                extra={
                    "model": selected_model.name,
                    "provider": selected_model.provider,
                    "error_code": mapped_err.code,
                    "retry_attempts": retry_attempts,
                    "attempt": attempt_idx,
                    "allow_fallback": allow_fallback,
                },
            )
            if not allow_fallback or attempt_idx >= max_model_attempts:
                break

        assert last_error is not None
        assert last_outcome is not None
        orig_name = original_model_name or (
            original_outcome.selected_model.name
            if original_outcome is not None
            else last_outcome.selected_model.name
        )
        final_status = (
            "timed_out" if last_error.code == "provider_timeout" else "failed"
        )
        trace = dict(last_outcome.decision_trace)
        trace.update(
            {
                "original_model": orig_name,
                "fallback_used": len(fallback_attempts) > 1,
                "fallback_attempts": fallback_attempts,
                "final_outcome": final_status,
                "error_code": last_error.code,
            }
        )
        self._persist_outcome(
            request_uuid=request_uuid,
            status=final_status,
            requested_model=payload.model,
            model_config=last_outcome.selected_model,
            policy_name=last_outcome.policy_name,
            policy_version=last_outcome.policy_version,
            safe_metadata={
                **safe_metadata,
                "fallback_used": len(fallback_attempts) > 1,
                "original_model": orig_name,
            },
            explanation=f"{last_outcome.explanation} Execution {final_status} ({last_error.code}).",
            decision_trace=trace,
            persist_decision=True,
            latency_ms=last_latency_ms,
            error_code=last_error.code,
            error_message=last_error.message,
        )
        raise last_error

    async def _complete_explicit(
        self,
        *,
        payload: ChatCompletionRequest,
        request_uuid: uuid.UUID,
        request_id_str: str,
        safe_metadata: dict[str, Any],
    ) -> ChatCompletionResponse:
        model_config = self._models.get_by_name(payload.model)

        allow_fallback = self._settings.fallback_enabled_for_explicit
        if payload.metadata and "allow_fallback" in payload.metadata:
            allow_fallback = bool(payload.metadata["allow_fallback"])

        provider_request = ProviderGenerationRequest(
            request_id=request_id_str,
            model=payload.model,
            messages=[
                ProviderMessage(role=m.role, content=m.content) for m in payload.messages
            ],
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
            top_p=payload.top_p,
            stop=payload.stop,
            stream=False,
        )

        # 1. Pre-generation validation (registered, enabled, circuit state, provider inventory)
        try:
            if model_config is not None:
                self._circuit_breaker.evaluate_eligibility(
                    self._db,
                    model_config.provider,
                    model_config.name,
                )
                cb_state = self._circuit_breaker.get_state(
                    self._db,
                    model_config.provider,
                    model_config.name,
                )
                if cb_state.value == "open":
                    raise CircuitBreakerOpenError(
                        f"Circuit breaker is open for model '{model_config.name}' ({model_config.provider}).",
                        details={"provider": model_config.provider, "model": model_config.name},
                    )
            resolved_cfg, provider = await self._provider_service.validate_and_resolve(
                payload.model
            )
        except AppError as exc:
            if (
                model_config is not None
                and isinstance(
                    exc,
                    (ProviderConnectionError, ProviderTimeoutError, ModelUnavailableError),
                )
            ):
                self._circuit_breaker.record_failure(
                    self._db,
                    model_config.provider,
                    model_config.name,
                    error_code=exc.code,
                )
            if allow_fallback:
                logger.warning(
                    "Explicit model pre-validation failed; invoking fallback",
                    extra={"model": payload.model, "error_code": exc.code},
                )
                return await self._complete_auto_routed(
                    payload=payload,
                    request_uuid=request_uuid,
                    request_id_str=request_id_str,
                    safe_metadata=safe_metadata,
                    initial_excluded={payload.model},
                    initial_failures=[
                        {
                            "model": payload.model,
                            "provider": model_config.provider if model_config else None,
                            "error_code": exc.code,
                            "error_message": exc.message,
                            "latency_ms": None,
                        }
                    ],
                    original_model_name=payload.model,
                )

            outcome_status = "timed_out" if exc.code == "provider_timeout" else "failed"
            self._persist_outcome(
                request_uuid=request_uuid,
                status=outcome_status,
                requested_model=payload.model,
                model_config=model_config,
                policy_name=EXPLICIT_POLICY_NAME,
                policy_version=EXPLICIT_POLICY_VERSION,
                safe_metadata=safe_metadata,
                explanation=(
                    f"Explicit selection of '{model_config.name}' failed pre-generation check ({exc.code})."
                    if model_config
                    else f"Requested model '{payload.model}' failed validation ({exc.code})."
                ),
                decision_trace={
                    "mode": "explicit_selection",
                    "requested_model": payload.model,
                    "selected_model": model_config.name if model_config else None,
                    "provider": model_config.provider if model_config else None,
                    "routing_applied": False,
                    "error_code": exc.code,
                },
                error_code=exc.code,
                error_message=exc.message,
            )
            raise

        # 2. Execute through CircuitBreakerManager + RetryExecutor
        scoped_request = provider_request.model_copy(
            update={"model": resolved_cfg.provider_model_name}
        )
        try:
            gen_resp, retry_attempts, retry_delays = await self._execute_with_retry_and_circuit(
                model_config=resolved_cfg,
                provider=provider,
                provider_request=scoped_request,
            )
        except AppError as exc:
            if (
                model_config is not None
                and isinstance(
                    exc,
                    (ProviderConnectionError, ProviderTimeoutError, ModelUnavailableError),
                )
            ):
                self._circuit_breaker.record_failure(
                    self._db,
                    model_config.provider,
                    model_config.name,
                    error_code=exc.code,
                )
            if allow_fallback:
                logger.warning(
                    "Explicit model execution failed; invoking fallback",
                    extra={"model": resolved_cfg.name, "error_code": exc.code},
                )
                return await self._complete_auto_routed(
                    payload=payload,
                    request_uuid=request_uuid,
                    request_id_str=request_id_str,
                    safe_metadata=safe_metadata,
                    initial_excluded={resolved_cfg.name},
                    initial_failures=[
                        {
                            "model": resolved_cfg.name,
                            "provider": resolved_cfg.provider,
                            "error_code": exc.code,
                            "error_message": exc.message,
                            "latency_ms": None,
                        }
                    ],
                    original_model_name=resolved_cfg.name,
                )

            outcome_status = "timed_out" if exc.code == "provider_timeout" else "failed"
            self._persist_outcome(
                request_uuid=request_uuid,
                status=outcome_status,
                requested_model=payload.model,
                model_config=resolved_cfg,
                policy_name=EXPLICIT_POLICY_NAME,
                policy_version=EXPLICIT_POLICY_VERSION,
                safe_metadata=safe_metadata,
                explanation=(
                    f"Explicitly selected '{resolved_cfg.name}' via '{resolved_cfg.provider}', "
                    f"but execution ended with error ({exc.code})."
                ),
                decision_trace={
                    "mode": "explicit_selection",
                    "requested_model": payload.model,
                    "selected_model": resolved_cfg.name,
                    "provider": resolved_cfg.provider,
                    "routing_applied": False,
                    "error_code": exc.code,
                },
                error_code=exc.code,
                error_message=exc.message,
            )
            raise

        input_tokens = gen_resp.usage.prompt_tokens if gen_resp.usage else None
        output_tokens = gen_resp.usage.completion_tokens if gen_resp.usage else None

        if gen_resp.status != "succeeded" or gen_resp.content is None:
            exc = _map_generation_failure_to_exception(gen_resp)
            if allow_fallback:
                logger.warning(
                    "Explicit model generation unsuccessful; invoking fallback",
                    extra={
                        "model": resolved_cfg.name,
                        "error_code": exc.code,
                        "retry_attempts": retry_attempts,
                    },
                )
                return await self._complete_auto_routed(
                    payload=payload,
                    request_uuid=request_uuid,
                    request_id_str=request_id_str,
                    safe_metadata=safe_metadata,
                    initial_excluded={resolved_cfg.name},
                    initial_failures=[
                        {
                            "model": resolved_cfg.name,
                            "provider": resolved_cfg.provider,
                            "error_code": exc.code,
                            "error_message": exc.message,
                            "latency_ms": gen_resp.latency_ms,
                            "retry_attempts": retry_attempts,
                        }
                    ],
                    original_model_name=resolved_cfg.name,
                )

            self._persist_outcome(
                request_uuid=request_uuid,
                status=gen_resp.status if gen_resp.status in {"failed", "timed_out"} else "failed",
                requested_model=payload.model,
                model_config=resolved_cfg,
                policy_name=EXPLICIT_POLICY_NAME,
                policy_version=EXPLICIT_POLICY_VERSION,
                safe_metadata={**safe_metadata, "retry_attempts": retry_attempts},
                explanation=(
                    f"Explicitly selected '{gen_resp.model}' via '{gen_resp.provider}', "
                    f"but generation ended with status '{gen_resp.status}' ({exc.code})."
                ),
                decision_trace={
                    "mode": "explicit_selection",
                    "requested_model": payload.model,
                    "selected_model": gen_resp.model,
                    "provider": gen_resp.provider,
                    "routing_applied": False,
                    "retry_attempts": retry_attempts,
                    "retry_delays_seconds": retry_delays,
                    "outcome": gen_resp.status,
                    "error_code": exc.code,
                },
                latency_ms=gen_resp.latency_ms,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                error_code=exc.code,
                error_message=exc.message,
            )
            raise exc

        explanation = (
            f"Explicitly selected registered model '{gen_resp.model}' "
            f"on provider '{gen_resp.provider}' (no adaptive routing applied)."
        )
        self._persist_outcome(
            request_uuid=request_uuid,
            status="succeeded",
            requested_model=payload.model,
            model_config=resolved_cfg,
            policy_name=EXPLICIT_POLICY_NAME,
            policy_version=EXPLICIT_POLICY_VERSION,
            safe_metadata={**safe_metadata, "retry_attempts": retry_attempts},
            explanation=explanation,
            decision_trace={
                "mode": "explicit_selection",
                "requested_model": payload.model,
                "selected_model": gen_resp.model,
                "provider": gen_resp.provider,
                "routing_applied": False,
                "retry_attempts": retry_attempts,
                "retry_delays_seconds": retry_delays,
            },
            latency_ms=gen_resp.latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

        logger.info(
            "Chat completion succeeded",
            extra={
                "model": gen_resp.model,
                "provider": gen_resp.provider,
                "latency_ms": gen_resp.latency_ms,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "retry_attempts": retry_attempts,
            },
        )

        usage = (
            ChatCompletionUsage(
                prompt_tokens=gen_resp.usage.prompt_tokens,
                completion_tokens=gen_resp.usage.completion_tokens,
                total_tokens=gen_resp.usage.total_tokens,
            )
            if gen_resp.usage is not None
            else None
        )

        return ChatCompletionResponse(
            id=request_id_str,
            created=int(time.time()),
            model=gen_resp.model,
            provider=gen_resp.provider,
            status="succeeded",
            latency_ms=gen_resp.latency_ms,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionMessage(content=gen_resp.content),
                    finish_reason=gen_resp.finish_reason,
                )
            ],
            usage=usage,
            routing=ChatCompletionRoutingInfo(
                policy_name=EXPLICIT_POLICY_NAME,
                policy_version=EXPLICIT_POLICY_VERSION,
                selected_model=gen_resp.model,
                provider=gen_resp.provider,
                explanation=explanation,
            ),
        )
