"""Unit tests for application settings and CORS validation."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_default_settings_use_compose_service_names() -> None:
    """Verify safe defaults without hardcoded DB credentials."""
    settings = Settings(_env_file=None)
    assert settings.database_url == ""
    assert settings.redis_url == "redis://redis:6379/0"
    assert settings.ollama_base_url == "http://ollama:11434"
    assert settings.api_v1_prefix == "/api/v1"


def test_cors_origins_parses_json_and_csv() -> None:
    """Verify CORS origins accept both JSON list and comma-separated string."""
    s_json = Settings(_env_file=None, cors_origins='["http://localhost:3000", "http://127.0.0.1:5173"]')
    assert s_json.cors_origins == ["http://localhost:3000", "http://127.0.0.1:5173"]

    s_csv = Settings(_env_file=None, cors_origins="http://localhost:3000, http://localhost:5173")
    assert s_csv.cors_origins == ["http://localhost:3000", "http://localhost:5173"]


def test_wildcard_cors_rejected_outside_development_and_with_credentials() -> None:
    """Verify unsafe wildcard CORS combinations are rejected."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production", cors_origins=["*"])

    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="development", cors_origins=["*"], cors_allow_credentials=True)


def test_log_level_and_api_prefix_normalization() -> None:
    """Verify log level and API prefix normalization and validation."""
    settings = Settings(_env_file=None, log_level="debug", api_v1_prefix="api/v1/")
    assert settings.log_level == "DEBUG"
    assert settings.api_v1_prefix == "/api/v1"

    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="VERBOSE")


def test_database_url_handles_special_chars_in_password() -> None:
    """Verify '@' and '%' in DB passwords do not corrupt host parsing."""
    from_parts = Settings(
        _env_file=None,
        postgres_host="postgres",
        postgres_port=5432,
        postgres_user="intelliroute",
        postgres_password="p@ss%word@123",
        postgres_db="intelliroute",
    )
    url_parts = from_parts.get_sqlalchemy_url()
    assert url_parts is not None
    assert url_parts.host == "postgres"
    assert url_parts.password == "p@ss%word@123"

    from_dsn = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://intelliroute:p@ss%word@123@postgres:5432/intelliroute",
    )
    url_dsn = from_dsn.get_sqlalchemy_url()
    assert url_dsn is not None
    assert url_dsn.host == "postgres"
    assert url_dsn.password == "p@ss%word@123"
