"""Provider/model circuit breaker synchronized with provider_health persistence."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from threading import RLock
import time

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import CircuitBreakerOpenError
from app.core.logging import get_logger
from app.database.repositories import ProviderHealthRepository

logger = get_logger(__name__)


class CircuitState(StrEnum):
    """Circuit breaker states."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class _CircuitRecord:
    state: CircuitState = CircuitState.CLOSED
    consecutive_failures: int = 0
    opened_at: float | None = None
    half_open_in_flight: int = 0


class CircuitBreakerManager:
    """Thread-safe provider/model circuit breaker synced with PostgreSQL provider_health."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        recovery_timeout_seconds: float = 30.0,
        half_open_max_calls: int = 1,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._recovery_timeout = max(0.01, recovery_timeout_seconds)
        self._half_open_max_calls = max(1, half_open_max_calls)
        self._clock = clock_fn
        self._lock = RLock()
        self._entries: dict[tuple[str, str], _CircuitRecord] = {}

    @classmethod
    def from_settings(cls, settings: Settings) -> "CircuitBreakerManager":
        return cls(
            failure_threshold=settings.circuit_breaker_failure_threshold,
            recovery_timeout_seconds=settings.circuit_breaker_recovery_timeout_seconds,
            half_open_max_calls=settings.circuit_breaker_half_open_max_calls,
        )

    def _hydrate_from_db(
        self,
        db: Session | None,
        key: tuple[str, str],
    ) -> _CircuitRecord:
        if key in self._entries:
            return self._entries[key]

        record = _CircuitRecord()
        if db is not None:
            provider, model_name = key
            row = ProviderHealthRepository(db).get_by_provider_and_model(provider, model_name)
            if row is not None:
                record.consecutive_failures = row.consecutive_failures or 0
                if row.state == "open":
                    record.state = CircuitState.OPEN
                    now_utc = datetime.now(timezone.utc)
                    if row.last_failure_at is not None:
                        last_fail = (
                            row.last_failure_at
                            if row.last_failure_at.tzinfo is not None
                            else row.last_failure_at.replace(tzinfo=timezone.utc)
                        )
                        elapsed = max(0.0, (now_utc - last_fail).total_seconds())
                        record.opened_at = self._clock() - elapsed
                    else:
                        record.opened_at = self._clock()
        self._entries[key] = record
        return record

    def _maybe_transition_open_to_half_open(
        self,
        db: Session | None,
        key: tuple[str, str],
        record: _CircuitRecord,
    ) -> None:
        if record.state != CircuitState.OPEN or record.opened_at is None:
            return
        elapsed = self._clock() - record.opened_at
        if elapsed < self._recovery_timeout:
            return

        record.state = CircuitState.HALF_OPEN
        record.half_open_in_flight = 0
        provider, model_name = key
        logger.info(
            "Circuit breaker transitioned from OPEN to HALF_OPEN",
            extra={
                "provider": provider,
                "model": model_name,
                "previous_state": CircuitState.OPEN.value,
                "new_state": CircuitState.HALF_OPEN.value,
            },
        )
        if db is not None:
            ProviderHealthRepository(db).upsert_status(
                provider=provider,
                model_name=model_name,
                state="degraded",
                is_success=None,
            )
            db.flush()

    def get_state(
        self,
        db: Session | None,
        provider: str,
        model_name: str,
    ) -> CircuitState:
        """Return current effective circuit state, transitioning expired OPEN to HALF_OPEN."""
        key = (provider, model_name)
        with self._lock:
            record = self._hydrate_from_db(db, key)
            self._maybe_transition_open_to_half_open(db, key, record)
            return record.state

    def evaluate_eligibility(
        self,
        db: Session | None,
        provider: str,
        model_name: str,
    ) -> tuple[bool, CircuitState, str | None]:
        """Check whether a candidate is eligible without reserving a HALF_OPEN trial slot."""
        key = (provider, model_name)
        with self._lock:
            record = self._hydrate_from_db(db, key)
            self._maybe_transition_open_to_half_open(db, key, record)
            if record.state == CircuitState.OPEN:
                return False, record.state, "Provider circuit breaker is 'open'."
            if (
                record.state == CircuitState.HALF_OPEN
                and record.half_open_in_flight >= self._half_open_max_calls
            ):
                return False, record.state, "Provider circuit breaker half-open trial limit reached."
            return True, record.state, None

    def acquire_or_raise(
        self,
        db: Session | None,
        provider: str,
        model_name: str,
    ) -> CircuitState:
        """Authorize a request against the circuit breaker or raise CircuitBreakerOpenError."""
        key = (provider, model_name)
        with self._lock:
            record = self._hydrate_from_db(db, key)
            self._maybe_transition_open_to_half_open(db, key, record)

            if record.state == CircuitState.OPEN:
                raise CircuitBreakerOpenError(
                    f"Circuit breaker is open for model '{model_name}' ({provider}).",
                    details={"provider": provider, "model": model_name, "state": "open"},
                )

            if record.state == CircuitState.HALF_OPEN:
                if record.half_open_in_flight >= self._half_open_max_calls:
                    raise CircuitBreakerOpenError(
                        f"Circuit breaker is half-open and trial capacity is full for '{model_name}'.",
                        details={"provider": provider, "model": model_name, "state": "half_open"},
                    )
                record.half_open_in_flight += 1

            return record.state

    def release_abandoned_trial(self, provider: str, model_name: str) -> None:
        """Release a HALF_OPEN slot if an unexpected error occurs before recording outcome."""
        key = (provider, model_name)
        with self._lock:
            record = self._entries.get(key)
            if record is not None and record.half_open_in_flight > 0:
                record.half_open_in_flight -= 1

    def record_success(
        self,
        db: Session | None,
        provider: str,
        model_name: str,
        *,
        latency_ms: int | None = None,
    ) -> CircuitState:
        """Record a successful call, closing HALF_OPEN circuits and syncing provider_health."""
        key = (provider, model_name)
        with self._lock:
            record = self._hydrate_from_db(db, key)
            prev_state = record.state
            record.state = CircuitState.CLOSED
            record.consecutive_failures = 0
            record.opened_at = None
            record.half_open_in_flight = 0

            if prev_state != CircuitState.CLOSED:
                logger.info(
                    "Circuit breaker recovered and transitioned to CLOSED",
                    extra={
                        "provider": provider,
                        "model": model_name,
                        "previous_state": prev_state.value,
                        "new_state": CircuitState.CLOSED.value,
                    },
                )

            if db is not None:
                ProviderHealthRepository(db).upsert_status(
                    provider=provider,
                    model_name=model_name,
                    state="healthy",
                    latency_ms=latency_ms,
                    is_success=True,
                )
                db.flush()

            return record.state

    def record_failure(
        self,
        db: Session | None,
        provider: str,
        model_name: str,
        *,
        latency_ms: int | None = None,
        error_code: str | None = None,
    ) -> CircuitState:
        """Record a failed call, opening circuit at threshold or on failed HALF_OPEN trial."""
        key = (provider, model_name)
        with self._lock:
            record = self._hydrate_from_db(db, key)
            prev_state = record.state
            if record.half_open_in_flight > 0:
                record.half_open_in_flight -= 1
            record.consecutive_failures += 1

            should_open = (
                prev_state == CircuitState.HALF_OPEN
                or record.consecutive_failures >= self._failure_threshold
            )

            if should_open:
                record.state = CircuitState.OPEN
                record.opened_at = self._clock()
                db_state = "open"
                if prev_state != CircuitState.OPEN:
                    logger.warning(
                        "Circuit breaker transitioned to OPEN",
                        extra={
                            "provider": provider,
                            "model": model_name,
                            "previous_state": prev_state.value,
                            "new_state": CircuitState.OPEN.value,
                            "consecutive_failures": record.consecutive_failures,
                            "failure_code": error_code,
                        },
                    )
            else:
                record.state = CircuitState.CLOSED
                db_state = "degraded"

            if db is not None:
                ProviderHealthRepository(db).upsert_status(
                    provider=provider,
                    model_name=model_name,
                    state=db_state,
                    latency_ms=latency_ms,
                    is_success=False,
                )
                db.flush()

            return record.state
