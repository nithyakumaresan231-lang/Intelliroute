"""Historical performance retrieval from request_logs and provider_health."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.database.repositories import ProviderHealthRepository
from app.models.model_config import ModelConfig
from app.models.provider_health import ProviderHealth
from app.models.request_log import RequestLog


@dataclass(frozen=True)
class HistoricalPerformance:
    """Measured recent performance and health state for a single registered model."""

    model_name: str
    window_minutes: int
    sample_count: int
    succeeded_count: int
    has_sufficient_history: bool
    success_rate: float | None
    avg_latency_ms: float | None
    provider_health_state: str
    consecutive_failures: int


class HistoricalPerformanceService:
    """Retrieves real latency and success metrics from PostgreSQL without fabrication."""

    def get_for_models(
        self,
        db: Session,
        models: Sequence[ModelConfig],
        settings: Settings,
    ) -> dict[str, HistoricalPerformance]:
        """Compute historical stats over the configured window for each model."""
        if not models:
            return {}

        model_names = [m.name for m in models]
        cutoff = datetime.now(timezone.utc) - timedelta(
            minutes=settings.routing_history_window_minutes
        )

        stmt = select(RequestLog).where(
            RequestLog.selected_model.in_(model_names),
            RequestLog.created_at >= cutoff,
            RequestLog.status.in_(("succeeded", "failed", "timed_out")),
        )
        logs = list(db.scalars(stmt).all())

        grouped: dict[str, list[RequestLog]] = {name: [] for name in model_names}
        for row in logs:
            if row.selected_model in grouped:
                grouped[row.selected_model].append(row)

        health_repo = ProviderHealthRepository(db)
        health_rows = health_repo.list_all()
        health_index: dict[tuple[str, str | None], ProviderHealth] = {
            (row.provider, row.model_name): row for row in health_rows
        }

        min_samples = settings.routing_min_history_samples
        results: dict[str, HistoricalPerformance] = {}

        for model in models:
            rows = grouped.get(model.name, [])
            sample_count = len(rows)
            succeeded_rows = [r for r in rows if r.status == "succeeded"]
            succeeded_count = len(succeeded_rows)

            has_sufficient_history = sample_count >= min_samples
            success_rate = (
                round(succeeded_count / sample_count, 4)
                if has_sufficient_history and sample_count > 0
                else None
            )

            latencies = [
                r.latency_ms for r in succeeded_rows if r.latency_ms is not None and r.latency_ms >= 0
            ]
            avg_latency_ms = (
                round(sum(latencies) / len(latencies), 2)
                if has_sufficient_history and len(latencies) >= min_samples
                else None
            )

            health_row = (
                health_index.get((model.provider, model.name))
                or health_index.get((model.provider, model.provider_model_name))
                or health_index.get((model.provider, None))
            )
            health_state = health_row.state if health_row is not None else "unknown"
            consecutive_failures = (
                health_row.consecutive_failures if health_row is not None else 0
            )

            results[model.name] = HistoricalPerformance(
                model_name=model.name,
                window_minutes=settings.routing_history_window_minutes,
                sample_count=sample_count,
                succeeded_count=succeeded_count,
                has_sufficient_history=has_sufficient_history,
                success_rate=success_rate,
                avg_latency_ms=avg_latency_ms,
                provider_health_state=health_state,
                consecutive_failures=consecutive_failures,
            )

        return results
