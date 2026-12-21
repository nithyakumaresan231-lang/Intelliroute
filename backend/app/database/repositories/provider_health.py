"""Repository for provider_health persistence operations."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.provider_health import ProviderHealth


class ProviderHealthRepository:
    """Data-access layer for provider and model health records."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_by_provider_and_model(
        self,
        provider: str,
        model_name: str | None,
    ) -> ProviderHealth | None:
        """Fetch the health record for a provider and optional model name."""
        if model_name is None:
            stmt = select(ProviderHealth).where(
                ProviderHealth.provider == provider,
                ProviderHealth.model_name.is_(None),
            )
        else:
            stmt = select(ProviderHealth).where(
                ProviderHealth.provider == provider,
                ProviderHealth.model_name == model_name,
            )
        return self._db.scalar(stmt)

    def list_all(self, *, provider: str | None = None) -> list[ProviderHealth]:
        """List health records, optionally filtered by provider."""
        stmt = select(ProviderHealth)
        if provider is not None:
            stmt = stmt.where(ProviderHealth.provider == provider)
        stmt = stmt.order_by(ProviderHealth.provider.asc(), ProviderHealth.model_name.asc())
        return list(self._db.scalars(stmt).all())

    def upsert_status(
        self,
        *,
        provider: str,
        model_name: str | None,
        state: str,
        latency_ms: int | None = None,
        is_success: bool | None = None,
    ) -> ProviderHealth:
        """Create or update health state for a provider/model pair."""
        now = datetime.now(timezone.utc)
        record = self.get_by_provider_and_model(provider, model_name)
        if record is None:
            record = ProviderHealth(
                provider=provider,
                model_name=model_name,
                state=state,
                consecutive_failures=0,
            )
            self._db.add(record)

        record.state = state
        if latency_ms is not None:
            record.last_latency_ms = latency_ms

        if is_success is True:
            record.consecutive_failures = 0
            record.last_success_at = now
        elif is_success is False:
            record.consecutive_failures = (record.consecutive_failures or 0) + 1
            record.last_failure_at = now

        record.updated_at = now
        self._db.flush()
        return record
