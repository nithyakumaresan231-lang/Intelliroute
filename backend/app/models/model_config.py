"""SQLAlchemy model for configured LLM models."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

if TYPE_CHECKING:
    from app.models.routing_decision import RoutingDecision

JSONB_VARIANT = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")


class ModelConfig(Base):
    """Configured model available to the IntelliRoute gateway."""

    __tablename__ = "model_configs"
    __table_args__ = (
        Index("ix_model_configs_enabled_priority", "enabled", "priority"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_model_name: Mapped[str] = mapped_column(String(160), nullable=False)
    base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    priority: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=100,
        server_default=text("100"),
    )
    capability_tags: Mapped[list[str]] = mapped_column(
        JSONB_VARIANT,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_memory_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB_VARIANT,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    routing_decisions: Mapped[list["RoutingDecision"]] = relationship(
        back_populates="selected_model",
    )
