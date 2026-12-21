"""Configurable exponential-backoff retry policy for transient provider failures."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import random
import time
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import (
    ProviderConnectionError,
    ProviderTimeoutError,
)
from app.core.logging import get_logger
from app.schemas.provider import ProviderGenerationResponse

logger = get_logger(__name__)

RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    ProviderTimeoutError,
    ProviderConnectionError,
    httpx.TimeoutException,
    httpx.RequestError,
)


@dataclass(frozen=True)
class RetryOutcome:
    """Execution summary returned by RetryExecutor."""

    response: ProviderGenerationResponse
    attempts: int
    retry_delays_seconds: list[float] = field(default_factory=list)


def is_retryable_response(response: ProviderGenerationResponse) -> bool:
    """Return True only when a failed/timed-out ProviderGenerationResponse is transient."""
    if response.status == "succeeded":
        return False
    if response.status == "timed_out":
        return True
    return response.error is not None and response.error.retryable


class RetryExecutor:
    """Executes provider generation calls with bounded exponential backoff and jitter."""

    def __init__(
        self,
        *,
        max_attempts: int = 3,
        initial_backoff_seconds: float = 0.25,
        max_backoff_seconds: float = 4.0,
        jitter_ratio: float = 0.25,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        rand_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._max_attempts = max(1, max_attempts)
        self._initial_backoff = max(0.0, initial_backoff_seconds)
        self._max_backoff = max(0.0, max_backoff_seconds)
        self._jitter_ratio = max(0.0, min(1.0, jitter_ratio))
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._rand = rand_fn

    @classmethod
    def from_settings(cls, settings: Settings) -> "RetryExecutor":
        return cls(
            max_attempts=settings.retry_max_attempts,
            initial_backoff_seconds=settings.retry_initial_backoff_seconds,
            max_backoff_seconds=settings.retry_max_backoff_seconds,
            jitter_ratio=settings.retry_jitter_ratio,
        )

    def compute_backoff(self, attempt_index: int) -> float:
        """Compute bounded exponential backoff with symmetric jitter for 1-based attempt."""
        base = min(
            self._max_backoff,
            self._initial_backoff * (2 ** max(0, attempt_index - 1)),
        )
        if base <= 0 or self._jitter_ratio <= 0:
            return round(base, 4)
        delta = base * self._jitter_ratio
        jittered = max(0.0, base + self._rand(-delta, delta))
        return round(min(self._max_backoff, jittered), 4)

    async def execute(
        self,
        fn: Callable[[], Awaitable[ProviderGenerationResponse]],
        *,
        model: str,
        provider: str,
        total_timeout_seconds: float | None = None,
    ) -> RetryOutcome:
        """Run fn() up to max_attempts, respecting total timeout budget."""
        deadline = (
            self._clock() + total_timeout_seconds
            if total_timeout_seconds is not None and total_timeout_seconds > 0
            else None
        )
        delays: list[float] = []

        for attempt in range(1, self._max_attempts + 1):
            try:
                response = await fn()
            except RETRYABLE_EXCEPTIONS as exc:
                if attempt >= self._max_attempts:
                    raise
                delay = self._bounded_delay(attempt, deadline)
                if delay is None:
                    raise
                delays.append(delay)
                logger.warning(
                    "Transient provider exception; scheduling retry",
                    extra={
                        "provider": provider,
                        "model": model,
                        "attempt": attempt,
                        "max_attempts": self._max_attempts,
                        "backoff_seconds": delay,
                        "error_type": type(exc).__name__,
                    },
                )
                await self._sleep(delay)
                continue

            if response.status == "succeeded" or not is_retryable_response(response):
                return RetryOutcome(
                    response=response,
                    attempts=attempt,
                    retry_delays_seconds=delays,
                )

            if attempt >= self._max_attempts:
                return RetryOutcome(
                    response=response,
                    attempts=attempt,
                    retry_delays_seconds=delays,
                )

            delay = self._bounded_delay(attempt, deadline)
            if delay is None:
                return RetryOutcome(
                    response=response,
                    attempts=attempt,
                    retry_delays_seconds=delays,
                )

            delays.append(delay)
            reason = response.error.code if response.error else response.status
            logger.warning(
                "Transient provider failure response; scheduling retry",
                extra={
                    "provider": provider,
                    "model": model,
                    "attempt": attempt,
                    "max_attempts": self._max_attempts,
                    "backoff_seconds": delay,
                    "failure_code": reason,
                },
            )
            await self._sleep(delay)

        raise RuntimeError("Retry loop exited unexpectedly")  # pragma: no cover

    def _bounded_delay(self, attempt: int, deadline: float | None) -> float | None:
        delay = self.compute_backoff(attempt)
        if deadline is None:
            return delay
        remaining = deadline - self._clock()
        if remaining <= 0.01:
            return None
        return round(min(delay, max(0.0, remaining - 0.01)), 4)
