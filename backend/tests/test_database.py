"""Unit tests for SQLAlchemy 2.x engine and session lifecycle."""

from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.database import session as db_session


def test_check_database_health_unconfigured() -> None:
    """Verify missing DATABASE_URL reports unconfigured cleanly."""
    settings = Settings(_env_file=None, database_url="")
    result = db_session.check_database_health(settings)
    assert result["status"] == "unconfigured"
    assert result["latency_ms"] is None


def test_check_database_health_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify SELECT 1 probe reports healthy when DB connection succeeds."""
    mock_conn = MagicMock()
    mock_engine = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn
    monkeypatch.setattr(db_session, "get_engine", lambda _cfg: mock_engine)

    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://user:secret@postgres:5432/intelliroute",
    )
    result = db_session.check_database_health(settings)
    assert result["status"] == "healthy"
    assert isinstance(result["latency_ms"], float)
    mock_conn.execute.assert_called_once()


def test_check_database_health_failure_does_not_leak_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify DB failure sanitizes error output without exposing DSN credentials."""
    mock_engine = MagicMock()
    mock_engine.connect.side_effect = OperationalError(
        "SELECT 1", {}, Exception("postgresql://user:super_secret@postgres:5432/db")
    )
    monkeypatch.setattr(db_session, "get_engine", lambda _cfg: mock_engine)

    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://user:super_secret@postgres:5432/db",
    )
    result = db_session.check_database_health(settings)
    assert result["status"] == "unhealthy"
    assert "super_secret" not in result["detail"]
    assert "OperationalError" in result["detail"]


def test_get_db_commits_closes_and_rolls_back_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify get_db closes session normally and rolls back on raised errors."""
    mock_session = MagicMock()
    monkeypatch.setattr(db_session, "get_session_factory", lambda: (lambda: mock_session))

    gen = db_session.get_db()
    yielded = next(gen)
    assert yielded is mock_session
    with pytest.raises(StopIteration):
        next(gen)
    mock_session.close.assert_called_once()
    mock_session.rollback.assert_not_called()

    mock_session.reset_mock()
    gen_err = db_session.get_db()
    next(gen_err)
    with pytest.raises(ValueError):
        gen_err.throw(ValueError("boom"))
    mock_session.rollback.assert_called_once()
    mock_session.close.assert_called_once()
