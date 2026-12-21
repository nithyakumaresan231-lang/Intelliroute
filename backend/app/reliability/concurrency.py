"""Bounded async request concurrency control for LLM generation."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.core.config import Settings
from app.core.exceptions import ConcurrencyLimitExceededError
from app.core.logging import get_logger

logger = get_logger(__name__)


class ConcurrencyLimiter:
    """Bounds simultaneous in-flight LLM generation requests with finite wait timeout."""

    def __init__(
        self,
        *,
        max_in_flight: int = 4,
        acquire_timeout_seconds: float = 0.5,
    ) -> None:
        self._max_in_flight = max(1, max_in_flight)
        self._acquire_timeout = max(0.0, acquire_timeout_seconds)
        self._semaphore = asyncio.Semaphore(self._max_in_flight)
        self._in_flight = 0

    @classmethod
    def from_settings(cls, settings: Settings) -> "ConcurrencyLimiter":
        return cls(
            max_in_flight=settings.concurrency_max_in_flight,
            acquire_timeout_seconds=settings.concurrency_acquire_timeout_seconds,
        )

    @property
    def max_in_flight(self) -> int:
        return self._max_in_flight

    @property
    def in_flight(self) -> int:
        return self._in_flight

    @asynccontextmanager
    async def acquire(self, *, request_id: str | None = None) -> AsyncIterator[None]:
        """Acquire a concurrency slot or raise ConcurrencyLimitExceededError without deadlock."""
        wait_timeout = max(0.001, self._acquire_timeout)
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=wait_timeout)
        except TimeoutError as exc:
            logger.warning(
                "Concurrency limit reached; rejecting generation request",
                extra={
                    "request_id": request_id,
                    "max_in_flight": self._max_in_flight,
                    "in_flight": self._in_flight,
                    "acquire_timeout_seconds": self._acquire_timeout,
                },
            )
            raise ConcurrencyLimitExceededError(
                "Maximum concurrent generation limit reached. Please retry shortly.",
                retry_after_seconds=1,
                details={"max_in_flight": self._max_in_flight},
            ) from exc

        self._in_flight += 1
        try:
            yield
        finally:
            self._in_flight = max(0, self._in_flight - 1)
            self._semaphore.release()
