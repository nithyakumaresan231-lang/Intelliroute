"""Application configuration loaded from environment variables."""

from functools import lru_cache
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

VALID_LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}


def parse_database_url(raw_url: str) -> URL:
    """Parse a database URL safely, preserving special characters like '@' in passwords."""
    if "://" not in raw_url:
        return make_url(raw_url)

    scheme, rest = raw_url.split("://", 1)
    if "/" in rest:
        authority, db_and_query = rest.split("/", 1)
    else:
        authority, db_and_query = rest, ""

    if authority.count("@") <= 1:
        return make_url(raw_url)

    # Split on the final '@' so unencoded '@' characters remain in the password.
    userinfo, hostport = authority.rsplit("@", 1)
    if ":" in userinfo:
        username, password = userinfo.split(":", 1)
    else:
        username, password = userinfo, None

    if ":" in hostport:
        host, port_str = hostport.rsplit(":", 1)
        port = int(port_str) if port_str else None
    else:
        host, port = hostport, None

    database = db_and_query.split("?", 1)[0] or None
    return URL.create(
        drivername=scheme,
        username=username or None,
        password=password,
        host=host or None,
        port=port,
        database=database,
    )


class Settings(BaseSettings):
    """Central configuration for IntelliRoute backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "IntelliRoute"
    app_env: str = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    backend_host: str = "0.0.0.0"
    backend_port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"
    log_format: str = "json"

    # Infrastructure connections (supplied via environment variables / .env)
    database_url: str = ""
    postgres_host: str = ""
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = ""
    postgres_user: str = ""
    postgres_password: str = ""

    redis_url: str = "redis://redis:6379/0"
    ollama_base_url: str = "http://ollama:11434"

    # Database pool settings
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=50)
    db_pool_timeout: int = Field(default=30, ge=1, le=120)
    db_echo: bool = False

    # Readiness probe timeout
    healthcheck_timeout_seconds: float = Field(default=2.0, gt=0.1, le=30.0)

    # Provider HTTP timeouts
    provider_connect_timeout_seconds: float = Field(default=5.0, gt=0.1, le=60.0)
    provider_request_timeout_seconds: float = Field(default=60.0, gt=0.5, le=600.0)

    # Routing & resource monitoring settings
    default_routing_policy: str = "adaptive"
    routing_weight_resource: float = Field(default=0.30, ge=0.0, le=1.0)
    routing_weight_latency: float = Field(default=0.25, ge=0.0, le=1.0)
    routing_weight_reliability: float = Field(default=0.30, ge=0.0, le=1.0)
    routing_weight_priority: float = Field(default=0.15, ge=0.0, le=1.0)
    routing_history_window_minutes: int = Field(default=60, ge=1, le=10080)
    routing_min_history_samples: int = Field(default=3, ge=1, le=1000)
    routing_latency_baseline_ms: int = Field(default=5000, ge=100, le=120000)

    resource_snapshot_interval_seconds: int = Field(default=15, ge=1, le=3600)
    resource_memory_reserve_mb: int = Field(default=256, ge=0, le=32768)
    enable_nvidia_smi: bool = True

    # Phase 6: Retry policy settings
    retry_max_attempts: int = Field(default=3, ge=1, le=10)
    retry_initial_backoff_seconds: float = Field(default=0.25, ge=0.0, le=30.0)
    retry_max_backoff_seconds: float = Field(default=4.0, ge=0.0, le=120.0)
    retry_jitter_ratio: float = Field(default=0.25, ge=0.0, le=1.0)

    # Phase 6: Circuit breaker settings
    circuit_breaker_failure_threshold: int = Field(default=3, ge=1, le=50)
    circuit_breaker_recovery_timeout_seconds: float = Field(default=30.0, ge=1.0, le=3600.0)
    circuit_breaker_half_open_max_calls: int = Field(default=1, ge=1, le=10)

    # Phase 6: Fallback settings
    fallback_enabled_for_auto: bool = True
    fallback_enabled_for_explicit: bool = False
    fallback_max_attempts: int = Field(default=3, ge=1, le=10)

    # Phase 6: Redis rate limiting settings
    rate_limit_enabled: bool = True
    rate_limit_requests: int = Field(default=60, ge=1, le=100_000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=86400)
    rate_limit_failure_mode: Literal["fail_open", "fail_closed"] = "fail_open"

    # Phase 6: Request concurrency controls
    concurrency_max_in_flight: int = Field(default=4, ge=1, le=256)
    concurrency_acquire_timeout_seconds: float = Field(default=0.5, ge=0.0, le=30.0)

    # CORS configuration (supports JSON array or comma-separated string)
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:5173"]
    )
    cors_allow_credentials: bool = True

    # Phase 8: Read-only benchmark artifact directory
    benchmark_reports_dir: str = ""

    def resolve_benchmark_reports_dir(self) -> Path:
        """Resolve the benchmark reports directory without hardcoding host paths."""
        if self.benchmark_reports_dir.strip():
            return Path(self.benchmark_reports_dir.strip())
        container_dir = Path("/app/benchmark_reports")
        if container_dir.exists():
            return container_dir
        return Path(__file__).resolve().parents[3] / "benchmarks" / "reports"

    def get_sqlalchemy_url(self) -> URL | None:
        """Return a safe SQLAlchemy URL object without raw string interpolation issues."""
        if self.postgres_host and self.postgres_user and self.postgres_db:
            return URL.create(
                drivername="postgresql+psycopg",
                username=self.postgres_user,
                password=self.postgres_password or None,
                host=self.postgres_host,
                port=self.postgres_port,
                database=self.postgres_db,
            )
        if self.database_url:
            return parse_database_url(self.database_url)
        return None

    @field_validator("app_env", mode="before")
    @classmethod
    def _normalize_app_env(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "development"
        return value.strip().lower()

    @field_validator("log_level", mode="before")
    @classmethod
    def _validate_log_level(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("log_level must be a string")
        normalized = value.strip().upper()
        if normalized not in VALID_LOG_LEVELS:
            raise ValueError(f"log_level must be one of {sorted(VALID_LOG_LEVELS)}")
        return normalized

    @field_validator("log_format", mode="before")
    @classmethod
    def _validate_log_format(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("log_format must be a string")
        normalized = value.strip().lower()
        if normalized not in {"json", "text"}:
            raise ValueError("log_format must be 'json' or 'text'")
        return normalized

    @field_validator("api_v1_prefix", mode="before")
    @classmethod
    def _normalize_api_prefix(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "/api/v1"
        prefix = value.strip()
        if not prefix.startswith("/"):
            prefix = f"/{prefix}"
        return prefix.rstrip("/") or "/api/v1"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            raw = value.strip()
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("cors_origins JSON value must be a list")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("cors_origins must be a list or comma-separated string")

    @model_validator(mode="after")
    def _validate_cors_safety(self) -> "Settings":
        if "*" in self.cors_origins and self.app_env != "development":
            raise ValueError("Wildcard CORS origin '*' is not permitted outside development")
        if "*" in self.cors_origins and self.cors_allow_credentials:
            raise ValueError("Wildcard CORS origin '*' cannot be combined with allow_credentials=True")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
