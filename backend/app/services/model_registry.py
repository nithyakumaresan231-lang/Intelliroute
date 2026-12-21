"""Model registry service and idempotent Ollama model verification/seeding."""

from dataclasses import dataclass
import time
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.database.repositories import ModelConfigRepository, ProviderHealthRepository
from app.models.model_config import ModelConfig
from app.models.provider_health import ProviderHealth

logger = get_logger(__name__)

INITIAL_OLLAMA_MODEL = "llama3.2:1b"


@dataclass(frozen=True)
class OllamaProbeResult:
    """Result of querying Ollama's local model inventory."""

    reachable: bool
    models: dict[str, dict[str, Any]]
    latency_ms: int | None
    reason: str | None = None


@dataclass(frozen=True)
class SeedResult:
    """Outcome of idempotent initial model verification and seeding."""

    model_name: str
    seeded: bool
    created: bool
    available: bool
    reason: str


@dataclass(frozen=True)
class ModelRegistryRecord:
    """Combined model configuration and latest health state."""

    config: ModelConfig
    health: ProviderHealth | None


def _extract_ollama_facts(entry: dict[str, Any]) -> dict[str, Any]:
    """Extract only factual fields reported by Ollama without inventing capabilities."""
    facts: dict[str, Any] = {"verified_in_ollama": True}
    if isinstance(entry.get("size"), int):
        facts["ollama_size_bytes"] = entry["size"]
    if isinstance(entry.get("digest"), str) and entry["digest"]:
        facts["ollama_digest"] = entry["digest"]
    details = entry.get("details")
    if isinstance(details, dict):
        for key in ("family", "parameter_size", "quantization_level", "format"):
            value = details.get(key)
            if isinstance(value, str) and value:
                facts[f"ollama_{key}"] = value
    return facts


def probe_ollama_models_sync(settings: Settings) -> OllamaProbeResult:
    """Query Ollama GET /api/tags synchronously without auto-pulling any model."""
    if not settings.ollama_base_url:
        return OllamaProbeResult(
            reachable=False,
            models={},
            latency_ms=None,
            reason="ollama_unconfigured",
        )

    url = f"{settings.ollama_base_url.rstrip('/')}/api/tags"
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=settings.healthcheck_timeout_seconds) as client:
            response = client.get(url)
        latency_ms = round((time.perf_counter() - started) * 1000)
        if response.status_code != 200:
            return OllamaProbeResult(
                reachable=False,
                models={},
                latency_ms=latency_ms,
                reason=f"ollama_http_{response.status_code}",
            )
        payload = response.json()
        raw_models = payload.get("models", [])
        indexed: dict[str, dict[str, Any]] = {}
        if isinstance(raw_models, list):
            for item in raw_models:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    indexed[item["name"]] = item
        return OllamaProbeResult(
            reachable=True,
            models=indexed,
            latency_ms=latency_ms,
        )
    except httpx.HTTPError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000)
        logger.warning(
            "Unable to query Ollama model tags",
            extra={"error_type": type(exc).__name__},
        )
        return OllamaProbeResult(
            reachable=False,
            models={},
            latency_ms=latency_ms,
            reason="ollama_unreachable",
        )


async def probe_ollama_models_async(settings: Settings) -> OllamaProbeResult:
    """Query Ollama GET /api/tags asynchronously without auto-pulling any model."""
    if not settings.ollama_base_url:
        return OllamaProbeResult(
            reachable=False,
            models={},
            latency_ms=None,
            reason="ollama_unconfigured",
        )

    url = f"{settings.ollama_base_url.rstrip('/')}/api/tags"
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=settings.healthcheck_timeout_seconds) as client:
            response = await client.get(url)
        latency_ms = round((time.perf_counter() - started) * 1000)
        if response.status_code != 200:
            return OllamaProbeResult(
                reachable=False,
                models={},
                latency_ms=latency_ms,
                reason=f"ollama_http_{response.status_code}",
            )
        payload = response.json()
        raw_models = payload.get("models", [])
        indexed: dict[str, dict[str, Any]] = {}
        if isinstance(raw_models, list):
            for item in raw_models:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    indexed[item["name"]] = item
        return OllamaProbeResult(
            reachable=True,
            models=indexed,
            latency_ms=latency_ms,
        )
    except httpx.HTTPError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000)
        logger.warning(
            "Unable to query Ollama model tags",
            extra={"error_type": type(exc).__name__},
        )
        return OllamaProbeResult(
            reachable=False,
            models={},
            latency_ms=latency_ms,
            reason="ollama_unreachable",
        )


class ModelRegistryService:
    """Coordinates model registry persistence, health mapping, and verified seeding."""

    def __init__(self, db: Session) -> None:
        self._db = db
        self._models = ModelConfigRepository(db)
        self._health = ProviderHealthRepository(db)

    def list_models(self, *, include_disabled: bool = False) -> list[ModelRegistryRecord]:
        """List registered models joined with their latest provider_health record."""
        configs = self._models.list_models(enabled_only=not include_disabled)
        health_rows = self._health.list_all()
        health_index: dict[tuple[str, str | None], ProviderHealth] = {
            (row.provider, row.model_name): row for row in health_rows
        }

        results: list[ModelRegistryRecord] = []
        for cfg in configs:
            health = (
                health_index.get((cfg.provider, cfg.name))
                or health_index.get((cfg.provider, cfg.provider_model_name))
                or health_index.get((cfg.provider, None))
            )
            results.append(ModelRegistryRecord(config=cfg, health=health))
        return results

    def get_model(self, name: str) -> ModelRegistryRecord:
        """Retrieve a single registered model and its health state."""
        cfg = self._models.get_by_name(name)
        if cfg is None:
            raise NotFoundError(
                f"Model '{name}' is not registered.",
                details={"model": name},
            )
        health = (
            self._health.get_by_provider_and_model(cfg.provider, cfg.name)
            or self._health.get_by_provider_and_model(cfg.provider, cfg.provider_model_name)
            or self._health.get_by_provider_and_model(cfg.provider, None)
        )
        return ModelRegistryRecord(config=cfg, health=health)

    def apply_ollama_seed_probe(
        self,
        probe: OllamaProbeResult,
        *,
        model_name: str = INITIAL_OLLAMA_MODEL,
    ) -> SeedResult:
        """Idempotently seed model_configs only if verified present in Ollama."""
        existing = self._models.get_by_name(model_name)

        if not probe.reachable:
            if existing is not None:
                self._health.upsert_status(
                    provider="ollama",
                    model_name=model_name,
                    state="unavailable",
                    latency_ms=probe.latency_ms,
                    is_success=False,
                )
                self._db.commit()
            return SeedResult(
                model_name=model_name,
                seeded=False,
                created=False,
                available=False,
                reason=probe.reason or "ollama_unreachable",
            )

        ollama_entry = probe.models.get(model_name)
        if ollama_entry is None:
            if existing is not None:
                self._health.upsert_status(
                    provider="ollama",
                    model_name=model_name,
                    state="unavailable",
                    latency_ms=probe.latency_ms,
                    is_success=False,
                )
                self._db.commit()
            return SeedResult(
                model_name=model_name,
                seeded=False,
                created=False,
                available=False,
                reason="model_not_found_in_ollama",
            )

        facts = _extract_ollama_facts(ollama_entry)
        _, created = self._models.upsert_seed(
            name=model_name,
            provider="ollama",
            provider_model_name=model_name,
            model_metadata=facts,
        )
        self._health.upsert_status(
            provider="ollama",
            model_name=model_name,
            state="healthy",
            latency_ms=probe.latency_ms,
            is_success=True,
        )
        self._db.commit()
        return SeedResult(
            model_name=model_name,
            seeded=True,
            created=created,
            available=True,
            reason="verified_and_seeded",
        )

    def sync_ollama_availability(self, probe: OllamaProbeResult) -> None:
        """Update provider_health for registered Ollama models from a probe result."""
        ollama_models = [
            cfg for cfg in self._models.list_models(enabled_only=False) if cfg.provider == "ollama"
        ]
        if not ollama_models:
            return

        for cfg in ollama_models:
            if not probe.reachable:
                self._health.upsert_status(
                    provider="ollama",
                    model_name=cfg.name,
                    state="unavailable",
                    latency_ms=probe.latency_ms,
                    is_success=False,
                )
            elif cfg.provider_model_name in probe.models:
                self._health.upsert_status(
                    provider="ollama",
                    model_name=cfg.name,
                    state="healthy",
                    latency_ms=probe.latency_ms,
                    is_success=True,
                )
            else:
                self._health.upsert_status(
                    provider="ollama",
                    model_name=cfg.name,
                    state="unavailable",
                    latency_ms=probe.latency_ms,
                    is_success=False,
                )
        self._db.commit()


def seed_initial_ollama_model_sync(
    db: Session,
    settings: Settings,
    *,
    model_name: str = INITIAL_OLLAMA_MODEL,
) -> SeedResult:
    """Verify Ollama model presence and idempotently seed it into PostgreSQL."""
    probe = probe_ollama_models_sync(settings)
    service = ModelRegistryService(db)
    return service.apply_ollama_seed_probe(probe, model_name=model_name)
